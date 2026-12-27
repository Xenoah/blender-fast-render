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
