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
    nodes: Vec<Node>,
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
    #[inline(always)]
    fn entry(&self, node: &Node, min_t: f32, max_t: f32) -> f32 {
        let a = (node.lo - self.o) * self.inv;
        let b = (node.hi - self.o) * self.inv;
        let lo = a.low(b);
        let hi = a.high(b);
        let t = max(lo.max(), min_t);
        let exit = min(-(-hi).max(), max_t);
        if t <= exit {
            t
        } else {
            f32::INFINITY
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
        Self {
            nodes,
            compact,
            raw,
        }
    }
    pub fn trace<const ANY: bool>(&self, ray: &Ray, t_min: f32, mut t_max: f32) -> Option<Hit> {
        let root = self.nodes.first()?;
        if ray.entry(root, t_min, t_max) >= t_max {
            return None;
        }
        let mut found = None;
        let mut stack = [(0usize, 0f32); 50];
        let mut n = 0;
        let mut id = 0;
        'visit: loop {
            let node = &self.nodes[id];
            if node.right < 0 {
                let start = node.left as usize;
                for tri in &self.compact[start..start + (-node.right) as usize] {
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
            } else {
                let a = node.left as usize;
                let b = node.right as usize;
                let ta = ray.entry(&self.nodes[a], t_min, t_max);
                let tb = ray.entry(&self.nodes[b], t_min, t_max);
                let (near, far, tn, tf) = if ta < tb {
                    (a, b, ta, tb)
                } else {
                    (b, a, tb, ta)
                };
                if tn < t_max {
                    if tf < t_max {
                        stack[n] = (far, tf);
                        n += 1;
                    }
                    id = near;
                    continue;
                }
            }
            while n > 0 {
                n -= 1;
                let (next, t) = stack[n];
                if t < t_max {
                    id = next;
                    continue 'visit;
                }
            }
            return found;
        }
    }
}
