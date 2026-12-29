// SPDX-License-Identifier: GPL-3.0-or-later
//! Small, loop-free RGB expression language evaluated for each surface or sky hit.
//! Rows 0..=material_count are [absolute start, length, diffuse reg, emissive reg,...];
//! header slot 4 marks Diffuse/Emission-only graphs. The last header describes
//! the world and slot 5 excludes diffuse rays when nonzero.
//! A negative output (-1) preserves the scalar input except for emission-only
//! graphs, which have no diffuse lobe.
//! Each subsequent instruction [op, a,b,c, x,y,z,w] writes the next RGB register.
use crate::math::V;

type Row = [f32; 8];
const LIMIT: usize = 96;

fn index(f: f32, count: usize) -> bool {
    f >= 0. && f < count as f32 && f.fract() == 0.
}

/// Check register references, headers and operands once before launching workers.
pub fn valid(code: &[Row], nm: usize) -> bool {
    if code.is_empty() {
        return true;
    }
    if code.len() <= nm || code.len() > (1 << 24) || !code.iter().flatten().all(|x| x.is_finite()) {
        return false;
    }
    code[..=nm].iter().all(|head| {
        if head[1] == 0. {
            return true;
        }
        if !index(head[1], LIMIT + 1) || !index(head[0], code.len()) || head[0] as usize <= nm {
            return false;
        }
        let len = head[1] as usize;
        let start = head[0] as usize;
        if head[2..4].iter().any(|&v| v != -1. && !index(v, len)) {
            return false;
        }
        let Some(ops) = code.get(start..start + len) else {
            return false;
        };
        ops.iter().enumerate().all(|(reg, row)| {
            if !index(row[0], 20) {
                return false;
            }
            let n = match row[0] as usize {
                0..=5 | 19 => 0,
                16 | 17 => 1,
                14 | 15 => 3,
                _ => 2,
            };
            row[1..1 + n].iter().all(|&x| index(x, reg))
        })
    })
}

#[derive(Clone, Copy, Default)]
pub struct Context {
    pub n: V,
    pub incoming: V,
    pub p: V,
    pub z: f32,
    pub camera: bool,
    pub base: V,
}

fn power(x: f32, y: f32) -> f32 {
    if x == 0. && y < 0. || x < 0. && y.fract() != 0. {
        0.
    } else {
        x.powf(y)
    }
}

fn div(x: f32, y: f32) -> f32 {
    if y == 0. {
        0.
    } else {
        x / y
    }
}

fn finite(x: f32) -> f32 {
    // Keep overflow in a poorly conditioned node chain out of the integrator.
    if x.is_finite() {
        x.clamp(-1.0e15, 1.0e15)
    } else {
        0.
    }
}

fn checker(p: V, scale: f32) -> bool {
    // Same infinitesimal offset as Blender at exact grid boundaries.
    let cell = |v: f32| ((v * scale + 1.0e-6) * 0.999999).floor() as i64;
    (cell(p.0) ^ cell(p.1) ^ cell(p.2)) & 1 != 0
}

/// For validated programs only. Returns optional base and emission colors.
#[inline(never)]
pub fn run(code: &[Row], id: usize, ctx: Context) -> (Option<V>, Option<V>) {
    let head = &code[id];
    let start = head[0] as usize;
    let len = head[1] as usize;
    let mut r = [V::ZERO; LIMIT];
    for (i, o) in code[start..start + len].iter().enumerate() {
        // Only access the operands used by the operation: other fields can carry padding.
        let a = || r[o[1] as usize];
        let b = || r[o[2] as usize];
        let c = || r[o[3] as usize];
        let binary = |f: fn(f32, f32) -> f32| {
            let (p, q) = (a(), b());
            V(f(p.0, q.0), f(p.1, q.1), f(p.2, q.2))
        };
        let v = match o[0] as u32 {
            0 => V(o[4], o[5], o[6]),
            1 => ctx.n,
            2 => ctx.incoming,
            3 => ctx.p,
            4 => V::ONE * ctx.z,
            5 => {
                if ctx.camera {
                    V::ONE
                } else {
                    V::ZERO
                }
            }
            6 => V::ONE * a().dot(b()),
            7 => {
                let n = b().unit();
                a() - n * (2. * n.dot(a()))
            }
            8 => a() * b(),
            9 => a() + b(),
            10 => a() - b(),
            11 => a().low(b()),
            12 => a().high(b()),
            13 => binary(power),
            14 => b() * (1. - a().0) + c() * a().0,
            15 => {
                if checker(a(), o[4]) {
                    b()
                } else {
                    c()
                }
            }
            16 => a().high(V::ZERO).low(V::ONE),
            17 => a().abs(),
            18 => binary(div),
            19 => ctx.base,
            _ => V::ZERO,
        };
        r[i] = V(finite(v.0), finite(v.1), finite(v.2));
    }
    let output = |n: f32| (n >= 0.).then(|| r[n as usize]);
    (output(head[2]), output(head[3]))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn invalid_or_recursive_programs_rejected() {
        assert!(valid(&[], 3));
        let mut ops = [[1., 1., -1., 0., 0., 0., 0., 0.], [0.; 8]];
        assert!(valid(&ops, 0));
        for (row, slot, v) in [
            (0, 0, 0.),
            (0, 1, 97.),
            (0, 2, 1.),
            (0, 3, -2.),
            (1, 0, 1.25),
            (1, 0, 20.),
            (1, 0, 9.),
            (1, 5, f32::NAN),
        ] {
            let prev = ops[row][slot];
            ops[row][slot] = v;
            assert!(!valid(&ops, 0));
            ops[row][slot] = prev;
        }
    }
    #[test]
    fn camera_only_tint_and_reflection() {
        let ops = [
            [2., 6., -1., 5., 0., 0., 0., 0.],
            [2., 6., -1., 5., 0., 0., 0., 0.],
            [1., 0., 0., 0., 0., 0., 0., 0.],
            [2., 0., 0., 0., 0., 0., 0., 0.],
            [7., 1., 0., 0., 0., 0., 0., 0.],
            [5., 0., 0., 0., 0., 0., 0., 0.],
            [8., 2., 3., 0., 0., 0., 0., 0.],
            [17., 4., 0., 0., 0., 0., 0., 0.],
        ];
        assert!(valid(&ops, 1));
        let mut ctx = Context {
            camera: true,
            n: V(0., 0., 1.),
            incoming: V(0., 0., 1.),
            ..Default::default()
        };
        assert_eq!(run(&ops, 0, ctx), (None, Some(V(0., 0., 1.))));
        ctx.camera = false;
        assert_eq!(run(&ops, 1, ctx), (None, Some(V::ZERO)));
    }
    #[test]
    fn diffuse_world_visibility_and_pure_emission() {
        use crate::{
            bvh::Mesh,
            integrator::{Material, Scene},
            sampling::Stream,
        };
        let mut tri = [[0.; 24]];
        tri[0][3] = 1.;
        tri[0][7] = 1.;
        for i in [11, 14, 17] {
            tri[0][i] = 1.;
        }
        let mut cam = [0.; 24];
        cam[0] = 0.25;
        cam[1] = 0.25;
        cam[2] = 1.;
        cam[3] = 1.;
        cam[11] = 10.;
        cam[22] = -1.;
        let render = |base, hide_diffuse| {
            let programs = [
                [2., 2., base, 1., 1., 0., 0., 0.],
                [4., 1., -1., 0., 0., hide_diffuse, 0., 0.],
                [0., 0., 0., 0., 0.5, 0.75, 1., 0.],
                [0., 0., 0., 0., 0.5, 0., 0., 0.],
                [0., 0., 0., 0., 0., 0.5, 1., 0.],
            ];
            assert!(valid(&programs, 1));
            let scene = Scene {
                mesh: Mesh::new(&tri),
                programs: &programs,
                mats: vec![Material::new(&[0.; 12])],
                lights: Default::default(),
                cam: &cam,
                bounces: 1,
                atlas: None,
                exact_shadows: false,
            };
            scene.sample(0, 0, Stream::new(23, 0, 42)).0
        };
        assert_eq!(render(0., 0.), V(0.5, 0.375, 1.));
        assert_eq!(render(0., 1.), V(0.5, 0., 0.));
        assert_eq!(render(-1., 0.), V(0.5, 0., 0.));
    }
    #[test]
    fn checker_and_math_boundaries() {
        assert_ne!(checker(V::ZERO, 1.), checker(V(-0.5, 0., 0.), 1.));
        assert_eq!(div(1., 0.), 0.);
        assert_eq!(power(-0.5, 0.5), 0.);
        assert_eq!(power(-2., 3.), -8.);
        assert_eq!(finite(power(1e30, 6.)), 0.);
    }
}
