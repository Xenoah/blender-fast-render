// SPDX-License-Identifier: GPL-3.0-or-later
use crate::{bvh::Hit, integrator::Material, math::V};
pub struct Atlas<'a> {
    pub uv: &'a [[f32; 6]],
    pub texels: &'a [[f32; 4]],
    pub materials: &'a [[f32; 12]],
}
impl Atlas<'_> {
    pub fn valid(&self) -> bool {
        self.materials.iter().all(|m| {
            let offset = m[0] as usize;
            let w = m[10] as usize;
            let h = m[11] as usize;
            (w == 0 && h == 0)
                || (w > 0
                    && h > 0
                    && w.checked_mul(h)
                        .and_then(|n| n.checked_add(offset))
                        .is_some_and(|end| end <= self.texels.len()))
        })
    }
    fn lookup(&self, offset: usize, w: usize, h: usize, u: f32, v: f32) -> V {
        fn axis(x: f32, len: usize) -> (usize, usize, f32) {
            let p = (x - x.floor()) * len as f32 - 0.5;
            let a = (p.floor() as isize).rem_euclid(len as isize) as usize;
            (a, if a + 1 < len { a + 1 } else { 0 }, p - p.floor())
        }
        let (x0, x1, fx) = axis(u, w);
        let (y0, y1, fy) = axis(v, h);
        let row = |y: usize| {
            let start = offset + y * w;
            V::of(&self.texels[start + x0]) * (1. - fx) + V::of(&self.texels[start + x1]) * fx
        };
        row(y0) * (1. - fy) + row(y1) * fy
    }
    pub fn material(&self, id: usize, hit: Hit) -> Material {
        let [au, av, bu, bv, cu, cv] = self.uv[hit.index];
        let u = au * (1. - hit.u - hit.v) + bu * hit.u + cu * hit.v;
        let v = av * (1. - hit.u - hit.v) + bv * hit.u + cv * hit.v;
        let mut m = self.materials[id];
        let V(r, g, b) = self.lookup(m[0] as usize, m[10] as usize, m[11] as usize, u, v);
        m[..3].copy_from_slice(&[r, g, b]);
        m[10] = 0.;
        m[11] = 0.;
        Material::new(&m)
    }
}
#[test]
fn repeat_and_bilinear_filter() {
    let texture = [
        [1., 0., 0., 1.],
        [0., 1., 0., 1.],
        [0., 0., 1., 1.],
        [1., 1., 1., 1.],
    ];
    let atlas = Atlas {
        uv: &[],
        texels: &texture,
        materials: &[],
    };
    assert_eq!(atlas.lookup(0, 2, 2, -0.75, 1.25), V(1., 0., 0.));
    assert_eq!(atlas.lookup(0, 2, 2, 0., 0.), V(0.5, 0.5, 0.5));
    assert_eq!(atlas.lookup(0, 2, 2, 0.5, 0.25), V(0.5, 0.5, 0.));
}
