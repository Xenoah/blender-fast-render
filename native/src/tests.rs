// SPDX-License-Identifier: GPL-3.0-or-later
use super::*;
use bvh::{Mesh, Ray};
use math::V;

fn triangle(x: f32, z: f32) -> [f32; 24] {
    let mut t = [0.; 24];
    t[..9].copy_from_slice(&[x, 0., z, x + 0.9, 0., z, x, 0.9, z]);
    t[11] = 1.;
    t[14] = 1.;
    t[17] = 1.;
    t
}
fn camera() -> [f32; 24] {
    [
        0., 0., 3., 1., -0.3, -0.3, 0., 0.01, 0.1, 0., 0., 100., 0., 0.1, 0., 0., 0.25, 0.5, 1.,
        0., 0., 0., -1., 0.,
    ]
}
fn render(threads: u32, tile: u32) -> Vec<[f32; 4]> {
    let tri = [triangle(0., 0.)];
    let m = [[0.7, 0.3, 0.1, 0., 0., 0., 0., 0.4, 1.5, 0., 0., 0.]];
    let lights = [[
        0., 0., 1., 1., 2., 2., 2., 0., 0., 0., 0., 0., 0., 0., 0., 0.,
    ]; 3];
    let cfg = [
        19, 17, 8, 3, tile, threads, 42, 1, 1, 3, 0, 0, 0, 4, 240000, 0,
    ];
    let mut out = vec![[0.; 4]; 19 * 17];
    let result = unsafe {
        astra_render(
            &cfg,
            &camera(),
            tri.as_ptr(),
            m.as_ptr(),
            lights.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            out.as_mut_ptr(),
            None,
            std::ptr::null_mut(),
            std::ptr::null(),
            0,
        )
    };
    assert_eq!(result, 0);
    out
}

#[test]
fn abi_layout() {
    assert_eq!(std::mem::size_of::<V>(), 12);
    assert_eq!(std::mem::size_of::<bvh::Node>(), 32);
    assert_eq!(astra_version(), 0x01000001);
}
#[test]
fn parallel_slab_clipping_and_nearest() {
    let mut tris: Vec<_> = (0..256)
        .map(|i| triangle((i / 8) as f32, (i % 8) as f32))
        .collect();
    tris.push([0.; 24]);
    let mesh = Mesh::new(&tris);
    for i in 0..32 {
        let r = Ray::new(V(i as f32 + 0.1, 0.3, 15.), V(0., 0., -1.));
        assert_eq!(mesh.trace::<false>(&r, 0., 20.).unwrap().index, i * 8 + 7);
        assert!(mesh.trace::<true>(&r, 0., 7.999).is_none());
        assert!((mesh.trace::<false>(&r, 8.1, 20.).unwrap().t - 9.).abs() < 1e-5);
        let r = Ray::new(V(i as f32 + 0.8, 0.8, 15.), V(0., 0., -1.));
        assert!(mesh.trace::<true>(&r, 0., 90.).is_none());
    }
}
#[test]
fn wide_tree_matches_scalar_brute_force() {
    let tris: Vec<_> = (0..1024)
        .map(|i| triangle((i % 21) as f32 * 0.5, (i / 21) as f32 * 0.5))
        .collect();
    let mesh = Mesh::new(&tris);
    for i in 1..500 {
        let mut rng = sampling::Stream::new(i, 7, 1234);
        let r = Ray::new(
            V(rng.scalar() * 15. - 2., rng.scalar(), 26.),
            V(0.04 - rng.scalar() * 0.08, 0., -1.).unit(),
        );
        let mut best = 100.;
        for tri in &tris {
            let t = (tri[2] - r.o.2) / r.d.2;
            let point = r.o + r.d * t;
            let u = point.0 - tri[0];
            if u >= 0. && u + point.1 <= 0.9 {
                best = f32::min(best, t)
            }
        }
        let hit = mesh.trace::<false>(&r, 0., 100.);
        assert!((hit.map_or(100., |h| h.t) - best).abs() < 1e-4);
        assert_eq!(mesh.trace::<true>(&r, 0., 100.).is_some(), best < 100.);
    }
}
#[test]
fn sample_strata() {
    let mut seen = [false; 64];
    for s in 0..64 {
        let (x, y) = sampling::Stream::new(243, s, 6).pair();
        let id = (x * 8.) as usize + 8 * (y * 8.) as usize;
        assert!(!seen[id]);
        seen[id] = true;
    }
}
#[test]
fn deterministic_tiles_and_partial_edges() {
    let expected = render(1, 4);
    assert_eq!(expected, render(4, 7));
    assert_eq!(expected, render(0, 128));
    assert_eq!(expected[0], [0.25, 0.5, 1., 1.]);
    assert!(expected[4 * 19 + 4][0] > 1.);
    assert!(expected
        .iter()
        .all(|p| p[3] == 1. && p.iter().all(|v| v.is_finite())));
}
#[test]
fn ffi_rejects_invalid_metadata_and_cancel() {
    let m = [[0.; 12]];
    let l = [[0.; 16]];
    let bad = [19, 17, 8, 3, 0, 4, 42, 1, 1, 1, 0, 0, 0, 4, 240000, 0];
    let good = [19, 17, 8, 3, 8, 4, 42, 1, 1, 1, 0, 0, 0, 4, 240000, 0];
    let mut out = vec![[0.; 4]; 19 * 17];
    extern "C" fn cancel(_: f32) -> i32 {
        1
    }
    let mut run = |cfg: &[u32; 16], tri: &[f32; 24]| unsafe {
        astra_render(
            cfg,
            &camera(),
            tri,
            m.as_ptr(),
            l.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            out.as_mut_ptr(),
            Some(cancel),
            std::ptr::null_mut(),
            std::ptr::null(),
            0,
        )
    };
    let mut t = triangle(0., 0.);
    assert_eq!(run(&bad, &t), -2);
    assert_eq!(run(&good, &t), 1);
    t[18] = 1.;
    assert_eq!(run(&good, &t), -3);
}
#[test]
fn empty_and_transparent() {
    let mut cam = camera();
    cam[15] = 1.;
    let scene = Scene {
        programs: &[],
        mesh: Mesh::new(&[]),
        mats: vec![],
        lights: Default::default(),
        cam: &cam,
        bounces: 3,
        atlas: None,
        exact_shadows: false,
    };
    assert_eq!(
        scene.sample(0, 0, sampling::Stream::new(1, 1, 1)),
        (V::ZERO, 0.)
    );
}

#[test]
fn parallel_bvh_preserves_order() {
    let t: Vec<_> = (0..40000)
        .map(|i| triangle((i % 200) as f32, (i / 200) as f32))
        .collect();
    let (tree, order) = bvh::build(&t);
    let (multi, perm) = bvh::build_with(&t, 4);
    assert_eq!(perm, order);
    assert_eq!(tree.len(), multi.len());
    for (a, b) in tree.iter().zip(multi) {
        assert_eq!((a.lo, a.hi, a.left, a.right), (b.lo, b.hi, b.left, b.right));
    }
}

#[test]
fn adaptive_modes_are_reproducible() {
    fn run(mode: u32, tile: u32, workers: u32, minimum: u32) -> (Vec<[f32; 4]>, u64) {
        let cfg = [
            19, 17, 8, 3, tile, workers, 42, 1, 1, 3, 0, 0, mode, minimum, 240000, 0,
        ];
        let tri = [triangle(0., 0.)];
        let m = [[0.7, 0.3, 0.1, 0., 0., 0., 0., 0.4, 1.5, 0., 0., 0.]];
        let l = [[
            0., 0., 1., 1., 2., 2., 2., 0., 0., 0., 0., 0., 0., 0., 0., 0.,
        ]; 3];
        let mut out = vec![[0.; 4]; 19 * 17];
        let mut stats = [0u64; 3];
        let status = unsafe {
            astra_render(
                &cfg,
                &camera(),
                tri.as_ptr(),
                m.as_ptr(),
                l.as_ptr(),
                std::ptr::null(),
                std::ptr::null(),
                out.as_mut_ptr(),
                None,
                &mut stats,
                std::ptr::null(),
                0,
            )
        };
        assert_eq!(status, 0);
        (out, stats[0])
    }
    let fixed = run(0, 4, 1, 4);
    assert_eq!(fixed.1, 19 * 17 * 8);
    assert_eq!(run(1, 8, 4, 8), fixed);
    for mode in [1, 2] {
        let a = run(mode, 4, 1, 4);
        assert_eq!(a, run(mode, 7, 4, 4));
        assert!(a.1 >= 19 * 17 * 4 && a.1 < fixed.1);
        assert_eq!(a.0[0], [0.25, 0.5, 1., 1.]);
    }
}
