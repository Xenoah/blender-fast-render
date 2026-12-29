// SPDX-License-Identifier: GPL-3.0-or-later
//! Every Blender viewport owns a native controller. Only a single, complete
//! scene, camera and frame can be pending, so navigation can't build a backlog.
//! Work never calls Python, bpy or a graphics API. Only owned copies cross over.
use crate::{
    bvh::Mesh,
    integrator::{Light, Material, Scene},
    math::V,
    sampling::Stream,
    textures::Atlas,
};
use std::{
    panic::{catch_unwind, AssertUnwindSafe},
    sync::{
        atomic::{AtomicUsize, Ordering::Relaxed},
        Arc, Condvar, Mutex, MutexGuard,
    },
    thread::{self, JoinHandle},
};

type Pixel = [f32; 4];

struct Snapshot {
    tris: Vec<[f32; 24]>,
    mats: Vec<[f32; 12]>,
    lights: Vec<[f32; 16]>,
    uv: Vec<[f32; 6]>,
    texels: Vec<Pixel>,
    programs: Vec<[f32; 8]>,
    workers: usize,
    exact: bool,
}

impl Snapshot {
    fn atlas(&self) -> Option<Atlas<'_>> {
        (!self.texels.is_empty()).then_some(Atlas {
            uv: &self.uv,
            texels: &self.texels,
            materials: &self.mats,
        })
    }
}

struct View {
    camera: [f32; 24],
    width: usize,
    height: usize,
    spp: u32,
    bounces: u32,
    seed: u32,
    revision: usize,
}

#[derive(Default)]
struct Mailbox {
    closing: bool,
    failed: bool,
    loaded: bool,
    scene: Option<Snapshot>,
    view: Option<View>,
    ready: Option<(u32, Vec<Pixel>)>,
}

#[derive(Default)]
struct Shared {
    pending: Mutex<Mailbox>,
    wake: Condvar,
    // Read without locking in the hot path, checked again under the mutex
    // before publication. The atomics themselves never publish scene data.
    revision: AtomicUsize,
}

impl Shared {
    fn lock(&self) -> MutexGuard<'_, Mailbox> {
        self.pending.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn wait_for(&self, condition: impl Fn(&Mailbox) -> bool) -> MutexGuard<'_, Mailbox> {
        self.wake
            .wait_while(self.lock(), |m| !m.closing && !condition(m))
            .unwrap_or_else(|e| e.into_inner())
    }

    fn run(&self) {
        loop {
            let snapshot = {
                let mut m = self.wait_for(|m| m.scene.is_some());
                if m.closing {
                    return;
                }
                m.scene.take().unwrap()
            };
            // The BVH lifetime is bound to the private scene, not a single
            // view. Camera changes neither rebuild it nor evict the F12 cache.
            let mesh = Mesh::parallel(&snapshot.tris, snapshot.workers);
            let mut mats = snapshot.mats.iter().map(Material::new).collect();
            let mut lights = snapshot.lights.iter().map(Light::new).collect();
            loop {
                let view = {
                    let mut m = self.wait_for(|m| m.scene.is_some() || m.view.is_some());
                    if m.closing {
                        return;
                    }
                    if m.scene.is_some() {
                        break;
                    }
                    m.view.take().unwrap()
                };
                // Rebind the short-lived camera without retaining a reference
                // to a previous iteration's stack.
                let frame_scene = Scene {
                    cam: &view.camera,
                    bounces: view.bounces,
                    mesh: mesh.clone(),
                    mats,
                    lights,
                    atlas: snapshot.atlas(),
                    programs: &snapshot.programs,
                    exact_shadows: snapshot.exact,
                };
                self.draw(&frame_scene, &view, snapshot.workers);
                mats = frame_scene.mats;
                lights = frame_scene.lights;
            }
        }
    }

    fn draw(&self, scene: &Scene<'_>, view: &View, workers: usize) {
        let canceled = || self.revision.load(Relaxed) != view.revision;
        let mut sums = vec![[0.0f32; 4]; view.width * view.height];
        let mut first = 0;
        while first < view.spp && !canceled() {
            let end = (first + first.clamp(1, 4)).min(view.spp);
            // Issue small non-overlapping pixel spans dynamically. Only their
            // allocation uses the mutex. No locks are held during ray tracing.
            let spans = Mutex::new(sums.chunks_mut(256).enumerate());
            thread::scope(|scope| {
                for _ in 0..workers.min((view.width * view.height).div_ceil(256)) {
                    scope.spawn(|| {
                        while !canceled() {
                            let Some((id, span)) = spans.lock().unwrap().next() else {
                                break;
                            };
                            for (j, p) in span.iter_mut().enumerate() {
                                if j % 16 == 0 && canceled() {
                                    return;
                                }
                                let pixel = id * 256 + j;
                                let x = pixel % view.width;
                                let y = pixel / view.width;
                                for sample in first..end {
                                    let stream = Stream::new(pixel as u32, sample, view.seed);
                                    let (V(r, g, b), alpha) = scene.sample(x, y, stream);
                                    p[0] += r;
                                    p[1] += g;
                                    p[2] += b;
                                    p[3] += alpha;
                                }
                            }
                        }
                    });
                }
            });
            if canceled() {
                return;
            }
            let inv = 1.0 / end as f32;
            let pixels: Vec<_> = sums.iter().map(|p| p.map(|v| v * inv)).collect();
            let mut m = self.lock();
            if canceled() {
                return;
            }
            m.ready = Some((end, pixels));
            first = end;
        }
    }
}

pub struct Preview {
    shared: Arc<Shared>,
    controller: JoinHandle<()>,
}

#[no_mangle]
pub extern "C" fn astra_view_create() -> *mut Preview {
    catch_unwind(|| {
        let shared = Arc::new(Shared::default());
        let worker = shared.clone();
        match thread::Builder::new()
            .name("bfr-view".into())
            .spawn(move || {
                if catch_unwind(AssertUnwindSafe(|| worker.run())).is_err() {
                    worker.lock().failed = true;
                }
            }) {
            Ok(controller) => Box::into_raw(Box::new(Preview { shared, controller })),
            Err(_) => std::ptr::null_mut(),
        }
    })
    .unwrap_or(std::ptr::null_mut())
}

// SAFETY: The caller supplies a readable, aligned buffer of count rows.
unsafe fn copy<const N: usize>(src: *const [f32; N], count: usize) -> Option<Vec<[f32; N]>> {
    if count == 0 {
        return Some(Vec::new());
    }
    if src.is_null() {
        return None;
    }
    let mut result = Vec::new();
    result.try_reserve_exact(count).ok()?;
    result.extend_from_slice(std::slice::from_raw_parts(src, count));
    Some(result)
}

/// # Safety
/// Handle must be live and calls on it serialized. cfg is the same 16-u32
/// layout as astra_render. Arrays are aligned and readable for the configured
/// row counts during the call. Null is allowed for empty arrays only.
#[no_mangle]
pub unsafe extern "C" fn astra_view_scene(
    handle: *mut Preview,
    cfg: *const [u32; 16],
    tri: *const [f32; 24],
    mat: *const [f32; 12],
    light: *const [f32; 16],
    uv: *const [f32; 6],
    texels: *const [f32; 4],
    programs: *const [f32; 8],
    program_count: usize,
) -> i32 {
    let (Some(handle), Some(c)) = (handle.as_ref(), cfg.as_ref()) else {
        return -1;
    };
    let load = || -> Option<i32> {
        let (nt, nm, nl, np) = (c[7] as usize, c[8] as usize, c[9] as usize, c[10] as usize);
        if nt > 100_000_000
            || nm == 0
            || nm > 16_777_216
            || nl > 1_000_000
            || np > 16_777_216
            || program_count > 16_777_216
            || c[5] > 256
        {
            return Some(-2);
        }
        let workers = if c[5] == 0 {
            thread::available_parallelism()
                .map_or(1, usize::from)
                .saturating_sub(1)
        } else {
            c[5] as usize
        }
        .clamp(1, 32);
        let scene = Snapshot {
            tris: copy(tri, nt)?,
            mats: copy(mat, nm)?,
            lights: copy(light, nl)?,
            uv: copy(uv, if np > 0 { nt } else { 0 })?,
            texels: copy(texels, np)?,
            programs: copy(programs, program_count)?,
            workers,
            exact: c[11] != 0,
        };
        if scene
            .tris
            .iter()
            .any(|t| !(0.0..nm as f32).contains(&t[18]))
        {
            return Some(-3);
        }
        if !scene.atlas().map_or_else(
            || scene.mats.iter().all(|m| m[10] == 0. && m[11] == 0.),
            |a| a.valid(),
        ) {
            return Some(-5);
        }
        if !crate::procedural::valid(&scene.programs, nm) {
            return Some(-6);
        }
        let s = &handle.shared;
        let mut m = s.lock();
        if m.failed {
            return Some(-1);
        }
        s.revision.fetch_add(1, Relaxed);
        m.ready = None;
        m.view = None;
        m.loaded = true;
        m.scene = Some(scene);
        s.wake.notify_one();
        Some(0)
    };
    catch_unwind(AssertUnwindSafe(load))
        .unwrap_or(None)
        .unwrap_or(-1)
}

/// # Safety
/// Handle must be live, calls serialized and cam readable for 24 aligned floats.
#[no_mangle]
pub unsafe extern "C" fn astra_view_start(
    handle: *mut Preview,
    cam: *const [f32; 24],
    width: u32,
    height: u32,
    spp: u32,
    bounces: u32,
    seed: u32,
) -> i32 {
    let (Some(handle), Some(cam)) = (handle.as_ref(), cam.as_ref()) else {
        return -1;
    };
    let (width, height) = (width as usize, height as usize);
    if width == 0
        || height == 0
        || width * height > 16_777_216
        || !(1..=65536).contains(&spp)
        || bounces > 32
        || !cam.iter().all(|x| x.is_finite())
    {
        return -2;
    }
    let s = &handle.shared;
    let mut m = s.lock();
    if m.failed || !m.loaded {
        return -1;
    }
    let revision = s.revision.fetch_add(1, Relaxed).wrapping_add(1);
    m.ready = None;
    m.view = Some(View {
        camera: *cam,
        width,
        height,
        spp,
        bounces,
        seed,
        revision,
    });
    s.wake.notify_one();
    0
}

/// # Safety
/// Handle must be live and calls serialized. pixels points to capacity aligned,
/// writable RGBA pixels. Returns zero if no newer image is pending.
#[no_mangle]
pub unsafe extern "C" fn astra_view_poll(
    handle: *mut Preview,
    pixels: *mut Pixel,
    capacity: usize,
) -> i32 {
    let Some(handle) = handle.as_ref() else {
        return -1;
    };
    let (spp, frame) = {
        let mut m = handle.shared.lock();
        if m.failed {
            return -1;
        }
        let Some((_, pixels_ready)) = &m.ready else {
            return 0;
        };
        if pixels.is_null() || capacity < pixels_ready.len() {
            return -1;
        }
        m.ready.take().unwrap()
    };
    std::ptr::copy_nonoverlapping(frame.as_ptr(), pixels, frame.len());
    spp as i32
}

/// # Safety
/// Pass a live handle once after all other calls on this handle have returned.
/// Null is a no-op. No references or worker threads survive this call.
#[no_mangle]
pub unsafe extern "C" fn astra_view_free(handle: *mut Preview) {
    if handle.is_null() {
        return;
    }
    let handle = Box::from_raw(handle);
    {
        let mut m = handle.shared.lock();
        m.closing = true;
        handle.shared.revision.fetch_add(1, Relaxed);
        handle.shared.wake.notify_one();
    }
    let _ = handle.controller.join();
}

#[test]
fn owned_snapshots_restart_and_shutdown() {
    use std::{
        ptr::null,
        time::{Duration, Instant},
    };

    let mut cfg = [0; 16];
    cfg[5] = 2;
    cfg[7] = 1;
    cfg[8] = 1;
    let mut tri = [0.; 24];
    tri[..9].copy_from_slice(&[-10., -10., 0., 20., -10., 0., -10., 20., 0.]);
    tri[11] = 1.;
    tri[14] = 1.;
    tri[17] = 1.;
    let mut mat = [0., 0., 0., 0., 1., 0.25, 0.125, 0.5, 1.5, 0., 0., 0.];
    let mut cam = [
        0., 0., 3., 1., 0., 0., 0., 0.01, 0.01, 0., 0., 100., 0., 0.01, 0., 0., 0., 0., 1., 0., 0.,
        0., -1., 0.,
    ];
    let handle = astra_view_create();
    assert!(!handle.is_null());
    let receive = |samples| {
        let mut out = [[0.; 4]; 33 * 37];
        let start = Instant::now();
        loop {
            let n = unsafe { astra_view_poll(handle, out.as_mut_ptr(), out.len()) };
            assert!(n >= 0 && n <= samples);
            if n == samples {
                assert_eq!(
                    unsafe { astra_view_poll(handle, out.as_mut_ptr(), out.len()) },
                    0
                );
                return out;
            }
            assert!(start.elapsed() < Duration::from_secs(5));
            thread::sleep(Duration::from_millis(1));
        }
    };
    unsafe {
        assert!(astra_view_start(handle, &cam, 33, 37, 1, 0, 42) < 0);
        assert_eq!(
            astra_view_scene(handle, &cfg, &tri, &mat, null(), null(), null(), null(), 0),
            0
        );
        mat[4] = 0.;
        mat[5] = 1.;
        assert_eq!(astra_view_start(handle, &cam, 33, 37, 5, 0, 42), 0);
        assert!(receive(5).iter().all(|p| *p == [1., 0.25, 0.125, 1.]));
        // Supersede a large unfinished image with one whose rays all miss.
        assert_eq!(astra_view_start(handle, &cam, 256, 256, 65536, 0, 42), 0);
        cam[0] = 100.;
        assert_eq!(astra_view_start(handle, &cam, 33, 37, 3, 0, 42), 0);
        cam[0] = 0.;
        assert!(receive(3).iter().all(|p| *p == [0., 0., 1., 1.]));
        assert_eq!(
            astra_view_scene(handle, &cfg, &tri, &mat, null(), null(), null(), null(), 0),
            0
        );
        assert_eq!(astra_view_start(handle, &cam, 33, 37, 7, 0, 42), 0);
        assert!(receive(7).iter().all(|p| *p == [0., 1., 0.125, 1.]));
        assert_eq!(astra_view_start(handle, &cam, 256, 256, 65536, 0, 42), 0);
        astra_view_free(handle);
    }
}
