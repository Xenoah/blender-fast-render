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

#[derive(Clone, Copy)]
pub struct Material {
    metal: f32,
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
    fn components(base: V, metal: f32, ior: f32) -> (V, V, f32) {
        let r = ((ior - 1.) / (ior + 1.)).powi(2);
        let f0 = V::ONE * (r * (1. - metal)) + base * metal;
        let diff = base * ((1. - metal) * (1. - r) * INV_PI);
        let p_spec = if diff.max() == 0. {
            1.
        } else {
            (f0.lum() / (f0.lum() + diff.lum() * std::f32::consts::PI)).clamp(0.1, 0.94)
        };
        (f0, diff, p_spec)
    }
    // A Diffuse BSDF has no Fresnel term, including at grazing angles.
    // components() always assigns a positive probability to the GGX lobe.
    fn lambert(&self, base: V) -> Self {
        let base = base.high(V::ZERO).low(V::ONE);
        Self {
            base,
            diff: base * INV_PI,
            p_spec: 0.,
            trans: 0.,
            ..*self
        }
    }
    fn recolor(&self, base: V) -> Self {
        let base = base.high(V::ZERO).low(V::ONE);
        let (f0, diff, p_spec) = Self::components(base, self.metal, self.ior);
        Self {
            base,
            f0,
            diff,
            p_spec,
            ..*self
        }
    }
    pub fn new(m: &[f32; 12]) -> Self {
        let base = V::of(m).high(V::ZERO).low(V::ONE);
        let metal = m[3].clamp(0., 1.);
        let ior = m[8].clamp(1., 4.);
        let trans = m[9].clamp(0., 1.) * (1. - metal);
        let (f0, diff, p_spec) = Self::components(base, metal, ior);
        let alpha = m[7].clamp(0.07, 1.).powi(2);
        let alpha2 = alpha * alpha;
        Self {
            metal,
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
        if m.p_spec == 0. {
            return (m.diff * c, c * INV_PI);
        }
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
    fn bounce(&self, front: bool, s: &mut Stream) -> Option<(V, V, f32, bool)> {
        let m = self.m;
        if m.p_spec == 0. {
            let wi = Frame::new(self.n).world(disk(s.pair()));
            let pdf = self.n.dot(wi) * INV_PI;
            return (pdf >= EPS).then_some((wi, m.base, pdf, true));
        }
        if m.trans > 0. && s.scalar() < m.trans {
            let eta = if front { 1. / m.ior } else { m.ior };
            let k = 1. - eta * eta * (1. - self.cos * self.cos);
            let f0 = ((1. - eta) / (1. + eta)).powi(2);
            if k <= 0. || s.scalar() < f0 + (1. - f0) * (1. - self.cos).powi(5) {
                return Some((self.n * (2. * self.cos) - self.wo, V::ONE, FAR, false));
            }
            return Some((
                self.n * (eta * self.cos - k.sqrt()) - self.wo * eta,
                m.base * (eta * eta),
                FAR,
                false,
            ));
        }
        let frame = Frame::new(self.n);
        let specular = s.scalar() < m.p_spec;
        let wi = if specular {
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
        Some((wi, brdf * (1. / pdf), pdf, !specular))
    }
}

// Retain scalar handling for the primary light and groups containing point
// or sun lights. The tail is packed once for four-wide direct lighting.
#[derive(Default)]
pub struct Lights {
    scalar: Vec<Light>,
    packets: Vec<area::Packet>,
}
impl FromIterator<Light> for Lights {
    fn from_iter<I: IntoIterator<Item = Light>>(lights: I) -> Self {
        let scalar: Vec<_> = lights.into_iter().collect();
        let n = scalar
            .iter()
            .skip(1)
            .rev()
            .take_while(|l| l.kind == 2)
            .count()
            / 4;
        let packets = scalar[scalar.len() - 4 * n..]
            .as_chunks::<4>()
            .0
            .iter()
            .map(|l| area::Packet::new(l))
            .collect();
        Self { scalar, packets }
    }
}

mod area {
    use super::*;
    use std::arch::x86_64::*;
    use std::ops::{Add, Div, Mul, Sub};
    // SSE2 is baseline on the two x86-64 targets. All values have four
    // independent lanes. No reductions or reassociation across lights.
    #[derive(Clone, Copy)]
    struct F(__m128);
    impl F {
        #[inline(always)]
        fn new(a: [f32; 4]) -> Self {
            Self(unsafe { _mm_setr_ps(a[0], a[1], a[2], a[3]) })
        }
        #[inline(always)]
        fn splat(x: f32) -> Self {
            Self(unsafe { _mm_set1_ps(x) })
        }
        #[inline(always)]
        fn sqrt(self) -> Self {
            Self(unsafe { _mm_sqrt_ps(self.0) })
        }
        #[inline(always)]
        fn max(self, x: f32) -> Self {
            Self(unsafe { _mm_max_ps(self.0, Self::splat(x).0) })
        }
        #[inline(always)]
        fn saturate(self) -> Self {
            Self(unsafe { _mm_min_ps(self.max(0.).0, Self::splat(1.).0) })
        }
        #[inline(always)]
        fn lane(self, i: usize) -> f32 {
            (unsafe { std::mem::transmute::<__m128, [f32; 4]>(self.0) })[i]
        }
    }
    macro_rules! binary {
        ($op:ident,$name:ident,$intrinsic:ident) => {
            impl $op for F {
                type Output = F;
                #[inline(always)]
                fn $name(self, rhs: F) -> F {
                    F(unsafe { $intrinsic(self.0, rhs.0) })
                }
            }
        };
    }
    binary!(Add, add, _mm_add_ps);
    binary!(Sub, sub, _mm_sub_ps);
    binary!(Mul, mul, _mm_mul_ps);
    binary!(Div, div, _mm_div_ps);
    #[derive(Clone, Copy)]
    struct Vector(F, F, F);
    impl Vector {
        #[inline(always)]
        fn broadcast(v: V) -> Self {
            Self(F::splat(v.0), F::splat(v.1), F::splat(v.2))
        }
        #[inline(always)]
        fn dot(self, b: Self) -> F {
            self.0 * b.0 + self.1 * b.1 + self.2 * b.2
        }
        #[inline(always)]
        fn lane(self, i: usize) -> V {
            V(self.0.lane(i), self.1.lane(i), self.2.lane(i))
        }
    }
    impl Mul<F> for Vector {
        type Output = Self;
        #[inline(always)]
        fn mul(self, t: F) -> Self {
            Self(self.0 * t, self.1 * t, self.2 * t)
        }
    }
    impl Mul for Vector {
        type Output = Self;
        #[inline(always)]
        fn mul(self, b: Self) -> Self {
            Self(self.0 * b.0, self.1 * b.1, self.2 * b.2)
        }
    }
    impl Add for Vector {
        type Output = Self;
        #[inline(always)]
        fn add(self, b: Self) -> Self {
            Self(self.0 + b.0, self.1 + b.1, self.2 + b.2)
        }
    }
    impl Sub for Vector {
        type Output = Self;
        #[inline(always)]
        fn sub(self, b: Self) -> Self {
            Self(self.0 - b.0, self.1 - b.1, self.2 - b.2)
        }
    }

    pub(super) struct Packet {
        pos: Vector,
        u: Vector,
        v: Vector,
        n: Vector,
        color: Vector,
        area: F,
    }

    impl Packet {
        pub(super) fn new(l: &[Light]) -> Self {
            let field = |read: fn(&Light) -> V| {
                Vector(
                    F::new(std::array::from_fn(|i| read(&l[i]).0)),
                    F::new(std::array::from_fn(|i| read(&l[i]).1)),
                    F::new(std::array::from_fn(|i| read(&l[i]).2)),
                )
            };
            Self {
                pos: field(|v| v.pos),
                u: field(|v| v.u),
                v: field(|v| v.v),
                n: field(|v| v.n),
                color: field(|v| v.color),
                area: F::new(std::array::from_fn(|i| l[i].area)),
            }
        }

        // Match Light::sample, Surface::eval and power while keeping the
        // order of random draws and the scalar reservoir reduction unchanged.
        #[inline]
        pub(super) fn direct(
            &self,
            p: V,
            geom: V,
            s: &Surface,
            stream: &mut Stream,
            mis: bool,
            mut accept: impl FnMut(V, f32, V),
        ) {
            let pairs: [_; 4] = std::array::from_fn(|_| stream.pair());
            let a = F::new(pairs.map(|t| t.0 - 0.5));
            let b = F::new(pairs.map(|t| t.1 - 0.5));
            let delta = self.pos - Vector::broadcast(p) + self.u * a + self.v * b;
            let d2 = delta.dot(delta).max(EPS);
            let t = d2.sqrt();
            let one = F::splat(1.);
            let wi = delta * (one / t);
            let factor = self.area * self.n.dot(wi).max(0.) / d2;
            let radiance = self.color * factor;
            let wo = Vector::broadcast(s.wo);
            let n = Vector::broadcast(s.n);
            let cos = wi.dot(n).max(0.);
            let flat = wi.dot(Vector::broadcast(geom));
            let h = wo + wi;
            let h = h * (one / h.dot(h).sqrt().max(1e-20));
            let nh = n.dot(h).saturate();
            let m = s.m;
            let a2 = F::splat(m.alpha2);
            let denom = nh * nh * (a2 - one) + one;
            let spec = F::splat(m.ggx_scale) / (denom * denom) * F::splat(0.25) * F::splat(s.g1);
            let g2 = F::splat(2.) * cos / (cos + (cos * cos * (one - a2) + a2).sqrt());
            let r = one - wo.dot(h).saturate();
            let r2 = r * r;
            let f = Vector::broadcast(m.f0) + Vector::broadcast(V::ONE - m.f0) * (r2 * r2 * r);
            let opaque = F::splat(1. - m.trans);
            let bsdf = (Vector::broadcast(m.diff) * cos + f * (spec * g2)) * opaque;
            let mut energy = bsdf * radiance;
            if mis {
                let pdf = (spec * F::splat(m.p_spec)
                    + cos * F::splat(INV_PI) * F::splat(1. - m.p_spec))
                    * opaque;
                let ratio = pdf / (one / factor);
                energy = energy * (one / (one + ratio * ratio));
            }
            for i in 0..4 {
                if flat.lane(i) <= 0. || cos.lane(i) <= 0. || radiance.lane(i).max() <= 0. {
                    continue;
                }
                accept(wi.lane(i), t.lane(i), energy.lane(i));
            }
        }
    }
}

pub struct Scene<'a> {
    pub mesh: Mesh<'a>,
    pub programs: &'a [[f32; 8]],
    pub mats: Vec<Material>,
    pub lights: Lights,
    pub cam: &'a [f32; 24],
    pub bounces: u32,
    pub atlas: Option<crate::textures::Atlas<'a>>,
    pub exact_shadows: bool,
}
impl Scene<'_> {
    pub fn sample(&self, x: usize, y: usize, stream: Stream) -> (V, f32) {
        self.path::<false, false>(x, y, stream, &mut crate::adaptive::Guide::default(), &mut 0)
    }
    pub fn tracked(&self, x: usize, y: usize, stream: Stream, seen: &mut u64) -> (V, f32) {
        self.path::<false, true>(x, y, stream, &mut crate::adaptive::Guide::default(), seen)
    }
    pub fn guided(
        &self,
        x: usize,
        y: usize,
        stream: Stream,
        guide: &mut crate::adaptive::Guide,
    ) -> (V, f32) {
        self.path::<true, false>(x, y, stream, guide, &mut 0)
    }
    fn path<const GUIDED: bool, const TRACK: bool>(
        &self,
        x: usize,
        y: usize,
        mut stream: Stream,
        guide: &mut crate::adaptive::Guide,
        seen: &mut u64,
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
        let mut diffuse_ray = false;
        for depth in 0..=self.bounces {
            let hit = self.mesh.trace::<false>(&ray, min_t, max_t);
            if depth > 0 {
                let end = hit.map_or(FAR, |h| h.t);
                for light in &self.lights.scalar {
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
                let mut environment = V::of(&c[16..]);
                let sky = self.mats.len();
                if !self.programs.is_empty() && self.programs[sky][1] > 0. {
                    if diffuse_ray && self.programs[sky][5] != 0. {
                        break;
                    }
                    let ctx = crate::procedural::Context {
                        incoming: -ray.d,
                        n: -ray.d,
                        p: ray.d,
                        camera: depth == 0,
                        z: 0.,
                        base: environment,
                    };
                    if let Some(color) = crate::procedural::run(self.programs, sky, ctx).1 {
                        environment = color;
                    }
                }
                sum = sum + throughput * environment;
                break;
            };
            let tri = &self.mesh.raw[h.index];
            let id = tri[18] as usize;
            if TRACK {
                *seen |= crate::history::bit(id);
            }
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
            let shaded;
            let mut emission = m.emit;
            if !self.programs.is_empty() && self.programs[id][1] > 0. {
                let ctx = crate::procedural::Context {
                    n,
                    incoming: -ray.d,
                    p,
                    z: (p - origin).dot(forward).abs(),
                    camera: depth == 0,
                    base: m.base,
                };
                let (base, emit) = crate::procedural::run(self.programs, id, ctx);
                if self.programs[id][4] != 0. {
                    shaded = m.lambert(base.unwrap_or(V::ZERO));
                    m = &shaded;
                } else if let Some(color) = base {
                    shaded = m.recolor(color);
                    m = &shaded;
                }
                if let Some(color) = emit {
                    emission = color;
                }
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
            if m.p_spec == 0. && m.base.max() == 0. {
                sum = sum + throughput * emission;
                break;
            }
            let surf = Surface::new(m, n, -ray.d);
            let offset = geom * (3e-6 * (1. + p.abs().max()));
            let mut local = emission;
            if m.trans < 1. {
                // For several lights use a single, weighted reservoir of
                // unoccluded contributions. A chosen candidate with probability
                // w / total gets total / w, so visibility is unbiased in expectation.
                // Keep the first source separate on camera hits to reduce variance.
                // Independent stream keeps the BSDF dimensions stable.
                let mut reservoir = stream.shadow_stream();
                let mut total = 0.;
                let separate = if self.exact_shadows || self.lights.scalar.len() <= 2 {
                    self.lights.scalar.len()
                } else {
                    usize::from(depth == 0)
                };
                let shadow_origin = p + offset;
                // Keep the original weight until visibility is known. Normalizing
                // every interim winner wastes work when it loses or is occluded.
                let mut chosen = (V::ZERO, 0., V::ZERO, 0.);
                let mut consider = |wi: V, dist: f32, contribution: V| {
                    let weight = contribution.lum();
                    if weight <= 0. {
                        return;
                    }
                    total += weight;
                    if reservoir.scalar() * total < weight || chosen.1 == 0. {
                        chosen = (wi, dist, contribution, weight);
                    }
                };
                let packets = if self.exact_shadows || m.p_spec == 0. {
                    &[][..]
                } else {
                    &self.lights.packets[..]
                };
                let count = self.lights.scalar.len() - 4 * packets.len();
                for (i, light) in self.lights.scalar[..count].iter().enumerate() {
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
                        consider(wi, dist, contribution);
                    }
                }
                for packet in packets {
                    packet.direct(
                        p,
                        geom,
                        &surf,
                        &mut stream,
                        depth < self.bounces,
                        &mut consider,
                    );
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
            let Some((wi, weight, pdf, diffuse)) = surf.bounce(front, &mut stream) else {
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
            diffuse_ray = diffuse;
            min_t = 0.;
            max_t = FAR;
        }
        (sum, 1.)
    }
}

// Preserve all RNG calls and operation ordering. Test the packet path
// against the scalar lighting calculation for visible and rejected lights.
#[test]
fn area_lighting_preserves_stream_and_contributions() {
    let lights: Vec<_> = (0..4)
        .map(|i| {
            let t = i as f32;
            Light::new(&[
                t - 1.,
                0.4 * t,
                0.5 + t,
                2.,
                3.,
                2.,
                1.,
                0.,
                2.,
                0.,
                0.,
                0.,
                0.,
                if i == 2 { -1. } else { 1. },
                0.,
                0.,
            ])
        })
        .collect();
    let packet = area::Packet::new(&lights);
    let geom = V(0., 0., 1.);
    for i in 0..512 {
        let v = i as f32 / 511.;
        let material = Material::new(&[0.9, 0.7, 0.2, v, 0., 0., 0., 1. - v, 1.5, v / 2., 0., 0.]);
        let surf = Surface::new(&material, V(v - 0.5, v, 0.2).unit(), V(0., 0.3, 1.).unit());
        let position = V(v * 2., v * 1.5, v * 3.);
        let mut rng = Stream::new(i, i % 16, 42);
        let mut reference = Stream::new(i, i % 16, 42);
        let mis = i % 2 == 0;
        let mut expected = vec![];
        for light in &lights {
            let (wi, dist, pdf, rad) = light.sample(position, &mut reference);
            let c = wi.dot(surf.n);
            if wi.dot(geom) <= 0. || c <= 0. || rad.max() <= 0. {
                continue;
            }
            let (bsdf, p_bsdf) = surf.eval(wi, c);
            let weight = if mis && pdf > 0. {
                power(pdf, p_bsdf)
            } else {
                1.
            };
            expected.push((wi, dist, bsdf * rad * weight));
        }
        let mut actual = vec![];
        packet.direct(position, geom, &surf, &mut rng, mis, |wi, dist, energy| {
            actual.push((wi, dist, energy))
        });
        assert_eq!(actual, expected);
        assert_eq!(rng.pair(), reference.pair());
    }
}
