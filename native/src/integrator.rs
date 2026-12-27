// SPDX-License-Identifier: GPL-3.0-or-later
use crate::{
    bvh::{Mesh, Ray},
    math::*,
    sampling::*,
};
use std::f32::consts::FRAC_1_PI as INV_PI;
const FAR: f32 = 1e30;
const EPS: f32 = 1e-7;
fn power(a: f32, b: f32) -> f32 {
    let r = b / a;
    1. / (1. + r * r)
}
fn fresnel(c: f32, f0: V) -> V {
    f0 + (V::ONE - f0) * (1. - c.clamp(0., 1.)).powi(5)
}

pub struct Material {
    base: V,
    textured: bool,
    emit: V,
    alpha: f32,
    alpha2: f32,
    ggx_scale: f32,
    trans: f32,
    ior: f32,
    f0: V,
    diff: V,
    p_spec: f32,
}
impl Material {
    pub fn new(m: &[f32; 12]) -> Self {
        let base = V::of(m).high(V::ZERO).low(V::ONE);
        let metal = m[3].clamp(0., 1.);
        let ior = m[8].clamp(1., 4.);
        let trans = m[9].clamp(0., 1.) * (1. - metal);
        let r = ((ior - 1.) / (ior + 1.)).powi(2);
        let f0 = V::ONE * (r * (1. - metal)) + base * metal;
        let diff = base * ((1. - metal) * (1. - r) * INV_PI);
        let p_spec = if diff.max() == 0. {
            1.
        } else {
            (f0.lum() / (f0.lum() + diff.lum() * std::f32::consts::PI)).clamp(0.1, 0.94)
        };
        let alpha = m[7].clamp(0.07, 1.).powi(2);
        let alpha2 = alpha * alpha;
        Self {
            base,
            textured: m[10] > 0.,
            emit: V::of(&m[4..]),
            alpha,
            alpha2,
            ggx_scale: alpha2 * INV_PI,
            trans,
            ior,
            f0,
            diff,
            p_spec,
        }
    }
}
pub struct Light {
    pos: V,
    kind: u32,
    color: V,
    u: V,
    v: V,
    n: V,
    area: f32,
    ud: V,
    vd: V,
}
impl Light {
    pub fn new(l: &[f32; 16]) -> Self {
        let u = V::of(&l[8..]);
        let v = V::of(&l[12..]);
        let normal = u.cross(v);
        let area = normal.length();
        let n = normal.unit();
        let ia = 1. / area.max(EPS);
        Self {
            pos: V::of(l),
            kind: l[3] as u32,
            color: V::of(&l[4..]),
            u,
            v,
            n,
            area,
            ud: v.cross(n) * ia,
            vd: n.cross(u) * ia,
        }
    }
    fn sample(&self, p: V, stream: &mut Stream) -> (V, f32, f32, V) {
        if self.kind == 1 {
            return (self.pos, FAR, 0., self.color);
        }
        let mut delta = self.pos - p;
        if self.kind == 2 {
            let (u, v) = stream.pair();
            delta = delta + self.u * (u - 0.5) + self.v * (v - 0.5);
        }
        let d2 = delta.dot(delta).max(EPS);
        let t = d2.sqrt();
        let wi = delta * (1. / t);
        if self.kind == 0 {
            return (wi, t, 0., self.color * (1. / d2));
        }
        let factor = self.area * self.n.dot(wi).max(0.) / d2;
        (wi, t, 1. / factor, self.color * factor)
    }
    #[inline]
    fn intersect(&self, ray: &Ray, tmax: f32, pdf: f32) -> Option<V> {
        let c = self.n.dot(ray.d);
        if c <= EPS {
            return None;
        }
        let t = (self.pos - ray.o).dot(self.n) / c;
        if t <= 0. || t >= tmax {
            return None;
        }
        let d = ray.o + ray.d * t - self.pos;
        if d.dot(self.ud).abs() > 0.5 || d.dot(self.vd).abs() > 0.5 {
            return None;
        }
        Some(self.color * power(pdf, t * t / (self.area * c)))
    }
}
struct Surface<'a> {
    m: &'a Material,
    n: V,
    wo: V,
    cos: f32,
    g1: f32,
}
impl<'a> Surface<'a> {
    fn new(m: &'a Material, n: V, wo: V) -> Self {
        let cos = n.dot(wo).max(EPS);
        let g1 = 2. / (cos + (cos * cos * (1. - m.alpha2) + m.alpha2).sqrt());
        Self { m, n, wo, cos, g1 }
    }
    // BRDF times cosine and the matching solid angle density. The half vector
    // distribution is GGX conditioned on visibility from the outgoing direction.
    #[inline]
    fn eval(&self, wi: V, c: f32) -> (V, f32) {
        let m = self.m;
        let h = (self.wo + wi).unit();
        let nh = self.n.dot(h).clamp(0., 1.);
        let a2 = m.alpha2;
        let denom = nh * nh * (a2 - 1.) + 1.;
        let p = m.ggx_scale / (denom * denom) * 0.25 * self.g1;
        let g2 = 2. * c / (c + (c * c * (1. - a2) + a2).sqrt());
        let f = fresnel(self.wo.dot(h), m.f0);
        (
            (m.diff * c + f * (p * g2)) * (1. - m.trans),
            (p * m.p_spec + c * INV_PI * (1. - m.p_spec)) * (1. - m.trans),
        )
    }
    fn bounce(&self, front: bool, s: &mut Stream) -> Option<(V, V, f32)> {
        let m = self.m;
        if m.trans > 0. && s.scalar() < m.trans {
            let eta = if front { 1. / m.ior } else { m.ior };
            let k = 1. - eta * eta * (1. - self.cos * self.cos);
            let f0 = ((1. - eta) / (1. + eta)).powi(2);
            if k <= 0. || s.scalar() < f0 + (1. - f0) * (1. - self.cos).powi(5) {
                return Some((self.n * (2. * self.cos) - self.wo, V::ONE, FAR));
            }
            return Some((
                self.n * (eta * self.cos - k.sqrt()) - self.wo * eta,
                m.base * (eta * eta),
                FAR,
            ));
        }
        let frame = Frame::new(self.n);
        let wi = if s.scalar() < m.p_spec {
            // Sample the projected visible normal disk of the stretched microsurface.
            let v = frame.local(self.wo);
            let vh = V(m.alpha * v.0, m.alpha * v.1, v.2).unit();
            let t1 = if vh.2 < 0.999999 {
                V(-vh.1, vh.0, 0.).unit()
            } else {
                V(1., 0., 0.)
            };
            let t2 = vh.cross(t1);
            let V(x, y, _) = disk(s.pair());
            let f = 0.5 * (1. + vh.2);
            let y = (1. - f) * (1. - x * x).max(0.).sqrt() + f * y;
            let nh = t1 * x + t2 * y + vh * (1. - x * x - y * y).max(0.).sqrt();
            let h = frame.world(V(nh.0 * m.alpha, nh.1 * m.alpha, nh.2.max(0.)).unit());
            h * (2. * h.dot(self.wo)) - self.wo
        } else {
            frame.world(disk(s.pair()))
        };
        let c = self.n.dot(wi);
        if c <= 0. {
            return None;
        }
        let (brdf, pdf) = self.eval(wi, c);
        if pdf < EPS {
            return None;
        }
        Some((wi, brdf * (1. / pdf), pdf))
    }
}

pub struct Scene<'a> {
    pub mesh: Mesh<'a>,
    pub mats: Vec<Material>,
    pub lights: Vec<Light>,
    pub cam: &'a [f32; 24],
    pub bounces: u32,
    pub atlas: Option<crate::textures::Atlas<'a>>,
    pub exact_shadows: bool,
}
impl Scene<'_> {
    pub fn sample(&self, x: usize, y: usize, stream: Stream) -> (V, f32) {
        self.path::<false>(x, y, stream, &mut crate::adaptive::Guide::default())
    }
    pub fn guided(
        &self,
        x: usize,
        y: usize,
        stream: Stream,
        guide: &mut crate::adaptive::Guide,
    ) -> (V, f32) {
        self.path::<true>(x, y, stream, guide)
    }
    fn path<const GUIDED: bool>(
        &self,
        x: usize,
        y: usize,
        mut stream: Stream,
        guide: &mut crate::adaptive::Guide,
    ) -> (V, f32) {
        let c = self.cam;
        let origin = V::of(c);
        let forward = V::of(&c[20..]);
        let (dx, dy) = stream.pair();
        let corner =
            V::of(&c[4..]) + V::of(&c[8..]) * (x as f32 + dx) + V::of(&c[12..]) * (y as f32 + dy);
        let mut ray = if c[3] != 0. {
            Ray::new(origin + corner, forward)
        } else {
            Ray::new(origin, corner.unit())
        };
        let scale = 1. / ray.d.dot(forward).max(EPS);
        let mut min_t = c[7] * scale;
        let mut max_t = c[11] * scale;
        let mut throughput = V::ONE;
        let mut sum = V::ZERO;
        let mut prev_pdf = 0.;
        for depth in 0..=self.bounces {
            let hit = self.mesh.trace::<false>(&ray, min_t, max_t);
            if depth > 0 {
                let end = hit.map_or(FAR, |h| h.t);
                for light in &self.lights {
                    if light.kind == 2 {
                        if let Some(value) = light.intersect(&ray, end, prev_pdf) {
                            sum = sum + throughput * value;
                        }
                    }
                }
            }
            let Some(h) = hit else {
                if depth == 0 && c[15] != 0. {
                    return (V::ZERO, 0.);
                }
                sum = sum + throughput * V::of(&c[16..]);
                break;
            };
            let tri = &self.mesh.raw[h.index];
            let id = tri[18] as usize;
            let mut m = &self.mats[id];
            let sampled;
            if m.textured {
                sampled = self
                    .atlas
                    .as_ref()
                    .expect("missing material atlas")
                    .material(id, h);
                m = &sampled;
            }
            let p = ray.o + ray.d * h.t;
            let a = V::of(tri);
            let g = (V::of(&tri[3..]) - a).cross(V::of(&tri[6..]) - a).unit();
            let front = ray.d.dot(g) < 0.;
            let geom = if front { g } else { -g };
            let mut n = (V::of(&tri[9..]) * (1. - h.u - h.v)
                + V::of(&tri[12..]) * h.u
                + V::of(&tri[15..]) * h.v)
                .unit();
            if n.dot(geom) < 0. {
                n = -n
            }
            if n.dot(ray.d) > -1e-5 {
                n = geom
            }
            if GUIDED && depth == 0 {
                *guide = crate::adaptive::Guide {
                    normal: n,
                    albedo: m.base,
                    depth: h.t,
                    surface: (id + 1) as u32
                        | if m.trans > 0. {
                            crate::adaptive::TRANSMISSION
                        } else {
                            0
                        },
                };
            }
            let surf = Surface::new(m, n, -ray.d);
            let offset = geom * (3e-6 * (1. + p.abs().max()));
            let mut local = m.emit;
            if m.trans < 1. {
                // For several lights use a single, weighted reservoir of
                // unoccluded contributions. A chosen candidate with probability
                // w / total gets total / w, so visibility is unbiased in expectation.
                // Keep the first source separate on camera hits to reduce variance.
                // Independent stream keeps the BSDF dimensions stable.
                let mut reservoir = stream.shadow_stream();
                let mut total = 0.;
                let separate = if self.exact_shadows || self.lights.len() <= 2 {
                    self.lights.len()
                } else {
                    usize::from(depth == 0)
                };
                let shadow_origin = p + offset;
                // Keep the original weight until visibility is known. Normalizing
                // every interim winner wastes work when it loses or is occluded.
                let mut chosen = (V::ZERO, 0., V::ZERO, 0.);
                for (i, light) in self.lights.iter().enumerate() {
                    let (wi, dist, pdf, radiance) = light.sample(p, &mut stream);
                    let cosine = wi.dot(n);
                    if wi.dot(geom) <= 0. || cosine <= 0. || radiance.max() <= 0. {
                        continue;
                    }
                    // For deterministic shadow tests, skip GGX on blocked samples.
                    // Reservoir candidates still require their unoccluded weights.
                    if i < separate
                        && self
                            .mesh
                            .trace::<true>(&Ray::new(shadow_origin, wi), 0., dist)
                            .is_some()
                    {
                        continue;
                    }
                    let (bsdf, p_bsdf) = surf.eval(wi, cosine);
                    let mis = if pdf > 0. && depth < self.bounces {
                        power(pdf, p_bsdf)
                    } else {
                        1.
                    };
                    let contribution = bsdf * radiance * mis;
                    if i < separate {
                        local = local + contribution;
                    } else {
                        let weight = contribution.lum();
                        if weight <= 0. {
                            continue;
                        }
                        total += weight;
                        if reservoir.scalar() * total < weight || chosen.1 == 0. {
                            chosen = (wi, dist, contribution, weight);
                        }
                    }
                }
                if total > 0.
                    && self
                        .mesh
                        .trace::<true>(&Ray::new(shadow_origin, chosen.0), 0., chosen.1)
                        .is_none()
                {
                    local = local + (chosen.2 * (1. / chosen.3)) * total;
                }
            }
            sum = sum + throughput * local;
            if depth == self.bounces {
                break;
            }
            let Some((wi, weight, pdf)) = surf.bounce(front, &mut stream) else {
                break;
            };
            if wi.dot(geom) <= 0. && m.trans == 0. {
                break;
            }
            throughput = throughput * weight;
            if throughput.max() < 1e-6 {
                break;
            }
            if depth >= 2 {
                let keep = throughput.max().clamp(0.1, 0.97);
                if stream.scalar() > keep {
                    break;
                }
                throughput = throughput * (1. / keep);
            }
            let start = if wi.dot(geom) > 0. {
                p + offset
            } else {
                p - offset
            };
            ray = Ray::new(start, wi);
            prev_pdf = pdf;
            min_t = 0.;
            max_t = FAR;
        }
        (sum, 1.)
    }
}
