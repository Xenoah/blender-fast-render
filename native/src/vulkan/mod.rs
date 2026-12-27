// SPDX-License-Identifier: GPL-3.0-or-later
//! Final-frame compute path tracer with hardware-dispatched KHR ray queries.
use ash::vk;
mod device;
type Result<T> = std::result::Result<T, String>;
trait Context<T> {
    fn at(self, which: &str) -> Result<T>;
}
impl<T> Context<T> for std::result::Result<T, vk::Result> {
    fn at(self, which: &str) -> Result<T> {
        self.map_err(|err| format!("{which}: {err:?}"))
    }
}

unsafe fn ffi(error: *mut u8, f: impl FnOnce() -> Result<()>) -> i32 {
    if error.is_null() {
        return -2;
    }
    *error = 0;
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(f))
        .unwrap_or_else(|_| Err("Vulkan backend panic".into()))
    {
        Ok(()) => 0,
        Err(msg) => {
            let n = msg.len().min(1023);
            std::ptr::copy_nonoverlapping(msg.as_ptr(), error, n);
            *error.add(n) = 0;
            if msg == "Cancelled" {
                1
            } else {
                -1
            }
        }
    }
}
/// # Safety
/// `info` and `error` are writable disjoint storage for one Info and 1024 bytes.
#[no_mangle]
pub unsafe extern "C" fn astra_vk_probe(
    nvidia: u32,
    info: *mut device::Info,
    error: *mut u8,
) -> i32 {
    ffi(error, || {
        if info.is_null() {
            return Err("Invalid probe arguments".into());
        }
        let loader = device::Loader::new()?;
        let target = loader.choose(nvidia != 0, None)?;
        let device = loader.open(&target)?;
        device.destroy_device(None);
        info.write(target.info);
        Ok(())
    })
}

mod gpu;
use crate::tiles::Progress;
use std::time::{Duration, Instant};

struct Clock {
    callback: Option<Progress>,
    done: u64,
    total: u64,
    cancelled: bool,
    when: Instant,
}
impl Clock {
    fn poll(&mut self, force: bool) {
        if !self.cancelled && (force || self.when.elapsed() > Duration::from_millis(60)) {
            self.cancelled = self
                .callback
                .is_some_and(|f| f(self.done as f32 / self.total as f32) != 0);
            self.when = Instant::now();
        }
    }
    fn check(&self) -> Result<()> {
        if self.cancelled {
            Err("Cancelled".into())
        } else {
            Ok(())
        }
    }
}
struct Job<'a> {
    frame: [u32; 8],
    jitter: [f32; 2],
    tri: &'a [[f32; 24]],
    mat: &'a [[f32; 12]],
    light: &'a [[f32; 16]],
    uv: &'a [[f32; 6]],
    tex: &'a [[f32; 4]],
    history: &'a [f32],
    output: &'a mut [[f32; 8]],
}
/// # Safety
/// All pointers are non-null, disjoint, aligned and valid through return.
/// cfg = [width,height,spp,bounces,seed,triangles,materials,lights,texels,temporal,nvidia].
/// UV has one row per triangle if texels>0. history holds 48 floats plus
/// 9 per triangle when temporal==2. Output has width*height rows and error
/// points to 1024 writable bytes. The progress callback must not unwind.
#[no_mangle]
pub unsafe extern "C" fn astra_vk_render(
    cfg: *const [u32; 11],
    uuid: *const [u8; 16],
    jitter: *const [f32; 2],
    tri: *const [f32; 24],
    mat: *const [f32; 12],
    light: *const [f32; 16],
    uv: *const [f32; 6],
    tex: *const [f32; 4],
    history: *const f32,
    output: *mut [f32; 8],
    callback: Option<Progress>,
    error: *mut u8,
) -> i32 {
    ffi(error, || {
        if cfg.is_null()
            || uuid.is_null()
            || jitter.is_null()
            || tri.is_null()
            || mat.is_null()
            || light.is_null()
            || uv.is_null()
            || tex.is_null()
            || history.is_null()
            || output.is_null()
        {
            return Err("Null input".into());
        }
        let [w, h, spp, bounces, seed, nt, nm, nl, np, mode, nvidia] = *cfg;
        let count = u64::from(w) * u64::from(h);
        if count == 0
            || count > 268435456
            || spp == 0
            || spp > 65536
            || bounces > 32
            || nt > 80_000_000
            || nm == 0
            || nm > 16_777_216
            || nl > 1_000_000
            || np > 16_777_216
            || mode > 2
            || seed > i32::MAX as u32
        {
            return Err("Invalid scene metadata".into());
        }
        let mut clock = Clock {
            callback,
            done: 0,
            total: count * u64::from(spp),
            cancelled: false,
            when: Instant::now(),
        };
        clock.poll(true);
        clock.check()?;
        let n = nt as usize;
        let job = Job {
            frame: [w, h, spp, bounces, seed, nt, nl, mode],
            jitter: *jitter,
            tri: std::slice::from_raw_parts(tri, n),
            mat: std::slice::from_raw_parts(mat, nm as usize),
            light: std::slice::from_raw_parts(light, nl as usize),
            uv: std::slice::from_raw_parts(uv, if np == 0 { 0 } else { n }),
            tex: std::slice::from_raw_parts(tex, np as usize),
            history: std::slice::from_raw_parts(history, if mode == 2 { 48 + 9 * n } else { 48 }),
            output: std::slice::from_raw_parts_mut(output, count as usize),
        };
        if job
            .tri
            .iter()
            .any(|r| !(0.0..nm as f32).contains(&r[18]) || r[18].fract() != 0.)
            || job.mat.iter().any(|m| {
                m[10] < 0.
                    || m[11] < 0.
                    || m[10].fract() != 0.
                    || m[11].fract() != 0.
                    || (m[10] > 0. && (m[0] < 0. || m[0].fract() != 0.))
            })
            || !(crate::textures::Atlas {
                uv: job.uv,
                texels: job.tex,
                materials: job.mat,
            })
            .valid()
        {
            return Err("Invalid texture or material index".into());
        }
        let loader = device::Loader::new()?;
        let target = loader.choose(nvidia != 0, Some(&*uuid))?;
        gpu::Gpu::open(loader, target)?.render(job, &mut clock)
    })
}
