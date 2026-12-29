// SPDX-License-Identifier: GPL-3.0-or-later
mod bvh;
mod history;
mod preview;
mod procedural;
#[no_mangle]
pub extern "C" fn astra_clear_cache() {
    bvh::clear_cache();
    history::clear();
}
mod adaptive;
mod integrator;
mod math;
mod sampling;
#[no_mangle]
pub extern "C" fn astra_version() -> u32 {
    0x01000001
}
/// # Safety
/// `tri` must address n rows, `nodes` must have space for 2*n rows and
/// `order` for n indices. All arrays must be aligned, live and disjoint.
#[no_mangle]
pub unsafe extern "C" fn astra_bvh(
    tri: *const [f32; 24],
    n: usize,
    nodes: *mut bvh::Node,
    order: *mut u32,
) -> usize {
    if n == 0 || n > 100_000_000 || tri.is_null() || nodes.is_null() || order.is_null() {
        return 0;
    }
    std::panic::catch_unwind(|| {
        let (tree, indices) = bvh::build(std::slice::from_raw_parts(tri, n));
        std::ptr::copy_nonoverlapping(tree.as_ptr(), nodes, tree.len());
        std::ptr::copy_nonoverlapping(indices.as_ptr(), order, n);
        tree.len()
    })
    .unwrap_or(0)
}
mod textures;
mod tiles;
use integrator::{Light, Material, Scene};
use tiles::{Plan, Progress};

/// # Safety
/// All buffers must be aligned and live for the synchronous call. config is
/// [w,h,spp,bounces,tile,threads,seed,n_tri,n_mat,n_light,n_texels,exact_shadows,mode,min_spp,noise_ppm,cache]. Input arrays must
/// have the indicated row count. UV rows are per triangle and optional
/// if n_texels=0. Cache bits 0/1 enable BVH and fixed-sample reuse, respectively. The disjoint writable output has w*h rows.
/// Optional stats must be writable and disjoint, three u64 values.
/// Programs supplies program_count rows of eight f32, or null for zero rows.
/// Progress runs only on the caller's thread and must not unwind.
#[no_mangle]
pub unsafe extern "C" fn astra_render(
    config: *const [u32; 16],
    camera: *const [f32; 24],
    tri: *const [f32; 24],
    mat: *const [f32; 12],
    light: *const [f32; 16],
    uv: *const [f32; 6],
    texels: *const [f32; 4],
    output: *mut [f32; 4],
    progress: Option<Progress>,
    stats: *mut [u64; 3],
    programs: *const [f32; 8],
    program_count: usize,
) -> i32 {
    if config.is_null()
        || camera.is_null()
        || tri.is_null()
        || mat.is_null()
        || light.is_null()
        || output.is_null()
    {
        return -1;
    }
    let render_one = || {
        let [width, height, samples, bounces, tile, threads, seed, nt, nm, nl, np, exact, mode, minimum, ppm, cache] =
            *config;
        let (w, h) = (width as usize, height as usize);
        if w == 0
            || h == 0
            || w * h > 268435456
            || !(1..=65536).contains(&samples)
            || mode > 2
            || !(2..=65536).contains(&minimum)
            || !(1000..=1000000).contains(&ppm)
            || cache > 3
            || bounces > 32
            || !(4..=128).contains(&tile)
            || threads > 256
            || nt > 100_000_000
            || nm == 0
            || nm > 16_777_216
            || nl > 1_000_000
            || np > 16_777_216
        {
            return -2;
        }
        let tris = std::slice::from_raw_parts(tri, nt as usize);
        if tris.iter().any(|t| !(0.0..nm as f32).contains(&t[18])) {
            return -3;
        }
        let materials = std::slice::from_raw_parts(mat, nm as usize);
        let atlas = if np == 0 {
            if materials.iter().any(|m| m[10] != 0. || m[11] != 0.) {
                return -5;
            }
            None
        } else {
            if uv.is_null() || texels.is_null() {
                return -5;
            }
            let atlas = textures::Atlas {
                uv: std::slice::from_raw_parts(uv, nt as usize),
                texels: std::slice::from_raw_parts(texels, np as usize),
                materials,
            };
            if !atlas.valid() {
                return -5;
            }
            Some(atlas)
        };
        if program_count > 4_194_304 || (program_count > 0 && programs.is_null()) {
            return -6;
        }
        let programs = if program_count == 0 {
            &[][..]
        } else {
            std::slice::from_raw_parts(programs, program_count)
        };
        if !procedural::valid(programs, nm as usize) {
            return -6;
        }
        let workers = if threads == 0 {
            std::thread::available_parallelism()
                .map_or(1, usize::from)
                .min(256)
        } else {
            threads as usize
        };
        let lights = std::slice::from_raw_parts(light, nl as usize);
        let saved = if mode == 0 && cache & 2 != 0 {
            history::Frame::start(history::Inputs {
                programs,
                config: *config,
                camera: &*camera,
                tri: tris,
                materials,
                lights,
                uv: atlas.as_ref().map_or(&[], |a| a.uv),
                atlas: atlas.as_ref().map_or(&[], |a| a.texels),
            })
        } else {
            history::clear();
            None
        };
        let started = std::time::Instant::now();
        let (mesh, reused) = bvh::Mesh::cached(tris, cache & 1 != 0, workers);
        let build_us = started.elapsed().as_micros() as u64;
        let scene = Scene {
            programs,
            mesh,
            atlas,
            exact_shadows: exact != 0,
            mats: materials.iter().map(Material::new).collect(),
            lights: lights.iter().map(Light::new).collect(),
            cam: &*camera,
            bounces,
        };
        let plan = Plan {
            w,
            h,
            tile: tile as usize,
            threads: workers,
            samples,
            mode,
            minimum: minimum.min(samples),
            noise: ppm as f32 * 1.0e-6,
            seed,
        };
        if let Some(paths) = plan.render(
            &scene,
            std::slice::from_raw_parts_mut(output, w * h),
            progress,
            saved.as_ref(),
        ) {
            if let Some(frame) = saved {
                frame.commit(samples);
            }
            if !stats.is_null() {
                *stats = [paths, build_us, reused as u64];
            }
            0
        } else {
            1
        }
    };
    std::panic::catch_unwind(render_one).unwrap_or(-4)
}

#[cfg(test)]
mod tests;

mod vulkan;
