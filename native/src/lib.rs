// SPDX-License-Identifier: GPL-3.0-or-later
mod bvh;
mod integrator;
mod math;
mod sampling;
#[no_mangle]
pub extern "C" fn astra_version() -> u32 {
    0x060300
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
mod tiles;
use integrator::{Light, Material, Scene};
use tiles::{Plan, Progress};

/// # Safety
/// All buffers must be aligned and live for the synchronous call. config is
/// [w,h,spp,bounces,tile,threads,seed,n_tri,n_mat,n_light]. Input arrays must
/// have the indicated row count. The disjoint writable output has w*h rows.
/// Progress runs only on the caller's thread and must not unwind.
#[no_mangle]
pub unsafe extern "C" fn astra_render(
    config: *const [u32; 10],
    camera: *const [f32; 24],
    tri: *const [f32; 24],
    mat: *const [f32; 12],
    light: *const [f32; 16],
    output: *mut [f32; 4],
    progress: Option<Progress>,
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
    std::panic::catch_unwind(|| {
        let [width, height, samples, bounces, tile, threads, seed, nt, nm, nl] = *config;
        let (w, h) = (width as usize, height as usize);
        if w == 0
            || h == 0
            || w * h > 268435456
            || !(1..=65536).contains(&samples)
            || bounces > 32
            || !(4..=128).contains(&tile)
            || threads > 256
            || nt > 100_000_000
            || nm == 0
            || nm > 16_777_216
            || nl > 1_000_000
        {
            return -2;
        }
        let tris = std::slice::from_raw_parts(tri, nt as usize);
        if tris.iter().any(|t| !(0.0..nm as f32).contains(&t[18])) {
            return -3;
        }
        let scene = Scene {
            mesh: bvh::Mesh::new(tris),
            mats: std::slice::from_raw_parts(mat, nm as usize)
                .iter()
                .map(Material::new)
                .collect(),
            lights: std::slice::from_raw_parts(light, nl as usize)
                .iter()
                .map(Light::new)
                .collect(),
            cam: &*camera,
            bounces,
        };
        let plan = Plan {
            w,
            h,
            tile: tile as usize,
            threads: if threads == 0 {
                std::thread::available_parallelism()
                    .map_or(1, usize::from)
                    .min(256)
            } else {
                threads as usize
            },
            samples,
            seed,
        };
        if plan.render(
            &scene,
            std::slice::from_raw_parts_mut(output, w * h),
            progress,
        ) {
            0
        } else {
            1
        }
    })
    .unwrap_or(-4)
}

#[cfg(test)]
mod tests;
