// SPDX-License-Identifier: GPL-3.0-or-later
use crate::math::*;
const BINS: usize = 12;
#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Node {
    pub lo: V,
    pub left: u32,
    pub hi: V,
    pub right: i32,
}
#[derive(Clone, Copy)]
struct Bound {
    lo: V,
    hi: V,
}
impl Bound {
    const EMPTY: Self = Self {
        lo: V(f32::MAX, f32::MAX, f32::MAX),
        hi: V(f32::MIN, f32::MIN, f32::MIN),
    };
    fn add(&mut self, p: V) {
        self.lo = self.lo.low(p);
        self.hi = self.hi.high(p);
    }
    fn include(&mut self, b: Self) {
        self.lo = self.lo.low(b.lo);
        self.hi = self.hi.high(b.hi);
    }
    fn cost(self, n: usize) -> f32 {
        if n == 0 {
            return 0.;
        }
        let d = self.hi - self.lo;
        (d.0 * d.1 + d.1 * d.2 + d.0 * d.2) * n as f32
    }
}
struct Prim {
    bound: Bound,
    center: V,
    index: u32,
}
fn build_inner(nodes: &mut Vec<Node>, p: &mut [Prim], offset: usize, depth: u32) -> usize {
    let mut bounds = Bound::EMPTY;
    let mut cb = Bound::EMPTY;
    for prim in p.iter() {
        bounds.include(prim.bound);
        cb.add(prim.center);
    }
    let root = nodes.len();
    nodes.push(Node {
        lo: bounds.lo,
        left: offset as u32,
        hi: bounds.hi,
        right: -(p.len() as i32),
    });
    if p.len() <= 4 || depth >= 48 {
        return root;
    }
    let mut best = bounds.cost(p.len() - 1);
    let mut choice = None;
    for k in 0..3 {
        let base = cb.lo.axis(k);
        let size = cb.hi.axis(k) - base;
        if size <= 1e-12 {
            continue;
        }
        let scale = BINS as f32 / size;
        let mut bins = [(Bound::EMPTY, 0usize); BINS];
        for t in p.iter() {
            let i = (((t.center.axis(k) - base) * scale) as usize).min(BINS - 1);
            bins[i].0.include(t.bound);
            bins[i].1 += 1;
        }
        let mut costs = [0.; BINS];
        let mut left = Bound::EMPTY;
        let mut count = 0;
        for i in 0..BINS - 1 {
            left.include(bins[i].0);
            count += bins[i].1;
            costs[i] = left.cost(count);
        }
        let mut right = Bound::EMPTY;
        count = 0;
        for i in (1..BINS).rev() {
            right.include(bins[i].0);
            count += bins[i].1;
            let cost = costs[i - 1] + right.cost(count);
            if cost < best {
                best = cost;
                choice = Some((k, base, scale, i));
            }
        }
    }
    if let Some((axis, base, scale, cut)) = choice {
        let mut mid = 0;
        for i in 0..p.len() {
            if (p[i].center.axis(axis) - base) * scale < cut as f32 {
                p.swap(mid, i);
                mid += 1;
            }
        }
        if mid > 0 && mid < p.len() {
            let (l, r) = p.split_at_mut(mid);
            let a = build_inner(nodes, l, offset, depth + 1);
            let b = build_inner(nodes, r, offset + mid, depth + 1);
            nodes[root].left = a as u32;
            nodes[root].right = b as i32;
        }
    }
    root
}
pub fn build(tri: &[[f32; 24]]) -> (Vec<Node>, Vec<u32>) {
    let mut p: Vec<_> = tri
        .iter()
        .enumerate()
        .map(|(i, t)| {
            let mut b = Bound::EMPTY;
            for k in [0, 3, 6] {
                b.add(V::of(&t[k..]));
            }
            Prim {
                bound: b,
                center: (b.lo + b.hi) * 0.5,
                index: i as u32,
            }
        })
        .collect();
    let mut nodes = Vec::with_capacity(tri.len());
    if !p.is_empty() {
        build_inner(&mut nodes, &mut p, 0, 0);
    }
    (nodes, p.iter().map(|v| v.index).collect())
}

// Geometry used on every ray is stored in leaf order. Normals and material
// stay in the original table and are fetched only for the winning triangle.
pub struct Mesh<'a> {
    nodes: Vec<Wide>,
    compact: Vec<Tri>,
    pub raw: &'a [[f32; 24]],
}
struct Tri {
    a: V,
    e1: V,
    e2: V,
    index: u32,
}
#[derive(Clone, Copy)]
pub struct Hit {
    pub index: usize,
    pub t: f32,
    pub u: f32,
    pub v: f32,
}
pub struct Ray {
    pub o: V,
    pub d: V,
    inv: V,
}
impl Ray {
    pub fn new(o: V, d: V) -> Self {
        fn inv(x: f32) -> f32 {
            if x.abs() < 1e-20 {
                1e20f32.copysign(x)
            } else {
                1. / x
            }
        }
        Self {
            o,
            d,
            inv: V(inv(d.0), inv(d.1), inv(d.2)),
        }
    }
}
// Collapse two levels of the binary SAH hierarchy into a four-lane node.
// A node occupies two aligned cache lines, including the four child links.
#[repr(C, align(64))]
#[derive(Default)]
struct Wide {
    lx: [f32; 4],
    hx: [f32; 4],
    ly: [f32; 4],
    hy: [f32; 4],
    lz: [f32; 4],
    hz: [f32; 4],
    link: [u32; 4],
    count: [u32; 4],
}
fn pack(tree: &[Node], id: usize, out: &mut Vec<Wide>) -> u32 {
    let here = out.len();
    out.push(Wide::default());
    let mut w = Wide {
        count: [u32::MAX; 4],
        ..Default::default()
    };
    let mut targets = [id; 4];
    let mut len = 1;
    if tree[id].right > 0 {
        len = 0;
        for i in [tree[id].left as usize, tree[id].right as usize] {
            let kid = tree[i];
            if kid.right < 0 {
                targets[len] = i;
                len += 1
            } else {
                targets[len] = kid.left as usize;
                targets[len + 1] = kid.right as usize;
                len += 2
            }
        }
    }
    for (k, &i) in targets[..len].iter().enumerate() {
        let n = tree[i];
        w.lx[k] = n.lo.0;
        w.ly[k] = n.lo.1;
        w.lz[k] = n.lo.2;
        w.hx[k] = n.hi.0;
        w.hy[k] = n.hi.1;
        w.hz[k] = n.hi.2;
        if n.right < 0 {
            w.link[k] = n.left;
            w.count[k] = (-n.right) as u32;
        } else {
            w.link[k] = pack(tree, i, out);
            w.count[k] = 0;
        }
    }
    out[here] = w;
    here as u32
}
impl Wide {
    #[inline(always)]
    fn entries(&self, ray: &Ray, t_min: f32, t_max: f32) -> (u32, [f32; 4]) {
        use std::arch::x86_64::*;
        // Safety: SSE2 is baseline for the two x86-64 targets. Each load/store
        // reads/writes exactly one complete four-float array, without alignment assumptions.
        unsafe {
            #[inline(always)]
            unsafe fn slab(l: &[f32; 4], h: &[f32; 4], o: f32, inv: f32) -> (__m128, __m128) {
                let v = _mm_set1_ps(inv);
                let p = _mm_set1_ps(o);
                let a = _mm_mul_ps(_mm_sub_ps(_mm_loadu_ps(l.as_ptr()), p), v);
                let b = _mm_mul_ps(_mm_sub_ps(_mm_loadu_ps(h.as_ptr()), p), v);
                (_mm_min_ps(a, b), _mm_max_ps(a, b))
            }
            let (x0, x1) = slab(&self.lx, &self.hx, ray.o.0, ray.inv.0);
            let (y0, y1) = slab(&self.ly, &self.hy, ray.o.1, ray.inv.1);
            let (z0, z1) = slab(&self.lz, &self.hz, ray.o.2, ray.inv.2);
            let near = _mm_max_ps(_mm_max_ps(x0, y0), _mm_max_ps(z0, _mm_set1_ps(t_min)));
            let far = _mm_min_ps(_mm_min_ps(x1, y1), _mm_min_ps(z1, _mm_set1_ps(t_max)));
            let mask = _mm_movemask_ps(_mm_cmple_ps(near, far));
            let mut t = [0.; 4];
            _mm_storeu_ps(t.as_mut_ptr(), near);
            (mask as u32, t)
        }
    }
}
impl<'a> Mesh<'a> {
    pub fn new(raw: &'a [[f32; 24]]) -> Self {
        let (nodes, order) = build(raw);
        let compact = order
            .into_iter()
            .map(|index| {
                let r = &raw[index as usize];
                let a = V::of(r);
                Tri {
                    a,
                    e1: V::of(&r[3..]) - a,
                    e2: V::of(&r[6..]) - a,
                    index,
                }
            })
            .collect();
        let mut packed = Vec::with_capacity(nodes.len() / 3);
        if !nodes.is_empty() {
            pack(&nodes, 0, &mut packed);
        }
        Self {
            nodes: packed,
            compact,
            raw,
        }
    }
    pub fn trace<const ANY: bool>(&self, ray: &Ray, t_min: f32, mut t_max: f32) -> Option<Hit> {
        self.nodes.first()?;
        let mut found = None;
        // At most three pending siblings per collapsed level, max binary depth 48.
        let mut stack = [(0u32, 0u32, 0f32); 76];
        let mut n = 1;
        while n > 0 {
            n -= 1;
            let (id, count, t) = stack[n];
            if t >= t_max {
                continue;
            }
            if count == 0 {
                let node = &self.nodes[id as usize];
                let (mut mask, times) = node.entries(ray, t_min, t_max);
                let base = n;
                while mask != 0 {
                    let k = mask.trailing_zeros() as usize;
                    mask &= mask - 1;
                    if node.count[k] == u32::MAX {
                        continue;
                    }
                    let time = times[k];
                    let mut j = n;
                    while j > base && stack[j - 1].2 < time {
                        stack[j] = stack[j - 1];
                        j -= 1
                    }
                    stack[j] = (node.link[k], node.count[k], time);
                    n += 1;
                }
            } else {
                let start = id as usize;
                for tri in &self.compact[start..start + count as usize] {
                    let p = ray.d.cross(tri.e2);
                    let det = tri.e1.dot(p);
                    if det.abs() < 1e-16 {
                        continue;
                    }
                    let inv = 1. / det;
                    let s = ray.o - tri.a;
                    let u = s.dot(p) * inv;
                    if !(0.0..=1.0).contains(&u) {
                        continue;
                    }
                    let q = s.cross(tri.e1);
                    let v = ray.d.dot(q) * inv;
                    if v < 0. || u + v > 1. {
                        continue;
                    }
                    let t = tri.e2.dot(q) * inv;
                    if t > t_min && t < t_max {
                        found = Some(Hit {
                            index: tri.index as usize,
                            t,
                            u,
                            v,
                        });
                        if ANY {
                            return found;
                        }
                        t_max = t;
                    }
                }
            }
        }
        found
    }
}
