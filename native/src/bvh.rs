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
fn build_inner(
    nodes: &mut Vec<Node>,
    p: &mut [Prim],
    offset: usize,
    depth: u32,
    workers: usize,
) -> usize {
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
            // Only split sufficiently large subtrees. Append the right-hand
            // nodes in the original depth-first order to preserve all ties.
            let (a, b) = if workers > 1 && l.len().min(r.len()) >= 8192 {
                let left_workers = (workers * l.len() / (l.len() + r.len())).clamp(1, workers - 1);
                std::thread::scope(|scope| {
                    let job = scope.spawn(move || {
                        let mut right = Vec::with_capacity(r.len());
                        build_inner(
                            &mut right,
                            r,
                            offset + mid,
                            depth + 1,
                            workers - left_workers,
                        );
                        right
                    });
                    let a = build_inner(nodes, l, offset, depth + 1, left_workers);
                    let b = nodes.len();
                    let mut right = job.join().expect("BVH worker");
                    for node in &mut right {
                        if node.right > 0 {
                            node.left += b as u32;
                            node.right += b as i32;
                        }
                    }
                    nodes.append(&mut right);
                    (a, b)
                })
            } else {
                let a = build_inner(nodes, l, offset, depth + 1, workers);
                let b = build_inner(nodes, r, offset + mid, depth + 1, workers);
                (a, b)
            };
            nodes[root].left = a as u32;
            nodes[root].right = b as i32;
        }
    }
    root
}
pub fn build(tri: &[[f32; 24]]) -> (Vec<Node>, Vec<u32>) {
    build_with(tri, 1)
}
pub(super) fn build_with(tri: &[[f32; 24]], workers: usize) -> (Vec<Node>, Vec<u32>) {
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
        build_inner(&mut nodes, &mut p, 0, 0, workers.min(16));
    }
    (nodes, p.iter().map(|v| v.index).collect())
}

// Geometry used on every ray is stored in leaf order. Normals and material
// stay in the original table and are fetched only for the winning triangle.
use std::sync::{Arc, Mutex};
const CACHE_MAX: usize = 256 * 1024 * 1024;
struct Cache {
    positions: Vec<[u32; 9]>,
    nodes: Arc<Vec<Wide>>,
    packets: Arc<Vec<Packet>>,
}
// Bounded one-entry acceleration cache. Never retain a Blender or NumPy pointer.
// A full position comparison avoids stale results even after remeshing, reordered
// instances, or changes smaller than a hash tolerance. Shading always reads raw.
static PREVIOUS: Mutex<Option<Cache>> = Mutex::new(None);
pub fn clear_cache() {
    *PREVIOUS.lock().unwrap_or_else(|e| e.into_inner()) = None;
}
pub struct Mesh<'a> {
    nodes: Arc<Vec<Wide>>,
    packets: Arc<Vec<Packet>>,
    pub raw: &'a [[f32; 24]],
}
#[repr(C, align(16))]
#[derive(Default)]
// Four triangles in structure-of-arrays form. Intersect them in parallel,
// preserving scalar dot-product order, strict bounds and first-hit ties.
struct Packet {
    a: [[f32; 4]; 3],
    e1: [[f32; 4]; 3],
    e2: [[f32; 4]; 3],
    indices: [u32; 4],
}
impl Packet {
    #[inline(always)]
    fn test<const ANY: bool>(&self, ray: &Ray, t_min: f32, t_max: f32) -> Option<Hit> {
        use std::arch::x86_64::*;
        // Safety: x86-64 SSE2, each vector load and store covers four valid floats.
        unsafe {
            let x = _mm_set1_ps(ray.d.0);
            let y = _mm_set1_ps(ray.d.1);
            let z = _mm_set1_ps(ray.d.2);
            let [a, b, c] = self.e1.each_ref().map(|e| _mm_loadu_ps(e.as_ptr()));
            let [l, m, n] = self.e2.each_ref().map(|e| _mm_loadu_ps(e.as_ptr()));
            let p0 = _mm_sub_ps(_mm_mul_ps(y, n), _mm_mul_ps(z, m));
            let p1 = _mm_sub_ps(_mm_mul_ps(z, l), _mm_mul_ps(x, n));
            let p2 = _mm_sub_ps(_mm_mul_ps(x, m), _mm_mul_ps(y, l));
            let dot = |x, y, z, a, b, c| {
                _mm_add_ps(
                    _mm_add_ps(_mm_mul_ps(x, a), _mm_mul_ps(y, b)),
                    _mm_mul_ps(z, c),
                )
            };
            let det = dot(a, b, c, p0, p1, p2);
            let one = _mm_set1_ps(1.);
            let zero = _mm_setzero_ps();
            let valid = _mm_cmpge_ps(_mm_andnot_ps(_mm_set1_ps(-0.), det), _mm_set1_ps(1e-16));
            // Replace rejected determinants with 1 before the reciprocal.
            let inv = _mm_div_ps(
                one,
                _mm_or_ps(_mm_and_ps(valid, det), _mm_andnot_ps(valid, one)),
            );
            let s0 = _mm_sub_ps(_mm_set1_ps(ray.o.0), _mm_loadu_ps(self.a[0].as_ptr()));
            let s1 = _mm_sub_ps(_mm_set1_ps(ray.o.1), _mm_loadu_ps(self.a[1].as_ptr()));
            let s2 = _mm_sub_ps(_mm_set1_ps(ray.o.2), _mm_loadu_ps(self.a[2].as_ptr()));
            let u = _mm_mul_ps(dot(s0, s1, s2, p0, p1, p2), inv);
            let mask = _mm_and_ps(
                valid,
                _mm_and_ps(_mm_cmpge_ps(u, zero), _mm_cmple_ps(u, one)),
            );
            let q0 = _mm_sub_ps(_mm_mul_ps(s1, c), _mm_mul_ps(s2, b));
            let q1 = _mm_sub_ps(_mm_mul_ps(s2, a), _mm_mul_ps(s0, c));
            let q2 = _mm_sub_ps(_mm_mul_ps(s0, b), _mm_mul_ps(s1, a));
            let v = _mm_mul_ps(dot(x, y, z, q0, q1, q2), inv);
            let t = _mm_mul_ps(dot(l, m, n, q0, q1, q2), inv);
            let inside = _mm_and_ps(_mm_cmpge_ps(v, zero), _mm_cmple_ps(_mm_add_ps(u, v), one));
            let hit = _mm_and_ps(
                _mm_cmpgt_ps(t, _mm_set1_ps(t_min)),
                _mm_cmplt_ps(t, _mm_set1_ps(t_max)),
            );
            let mut bits = _mm_movemask_ps(_mm_and_ps(_mm_and_ps(mask, inside), hit)) as u32;
            if bits == 0 {
                return None;
            }
            let mut ts = [0.; 4];
            let mut us = [0.; 4];
            let mut vs = [0.; 4];
            _mm_storeu_ps(ts.as_mut_ptr(), t);
            _mm_storeu_ps(us.as_mut_ptr(), u);
            _mm_storeu_ps(vs.as_mut_ptr(), v);
            let mut i = bits.trailing_zeros() as usize;
            bits &= bits - 1;
            while !ANY && bits != 0 {
                let j = bits.trailing_zeros() as usize;
                if ts[j] < ts[i] {
                    i = j;
                }
                bits &= bits - 1;
            }
            Some(Hit {
                index: self.indices[i] as usize,
                t: ts[i],
                u: us[i],
                v: vs[i],
            })
        }
    }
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
    pub fn cached(raw: &'a [[f32; 24]], enabled: bool, workers: usize) -> (Self, bool) {
        if !enabled || raw.len() < 64 || raw.len() * 36 > CACHE_MAX {
            clear_cache();
            return (Self::parallel(raw, workers), false);
        }
        fn bits(t: &[f32; 24]) -> [u32; 9] {
            std::array::from_fn(|i| t[i].to_bits())
        }
        {
            let mut guard = PREVIOUS.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(c) = guard.as_ref() {
                if c.positions.len() == raw.len()
                    && raw.iter().zip(&c.positions).all(|(t, p)| bits(t) == *p)
                {
                    return (
                        Self {
                            nodes: c.nodes.clone(),
                            packets: c.packets.clone(),
                            raw,
                        },
                        true,
                    );
                }
            }
            *guard = None;
        }
        let mesh = Self::parallel(raw, workers);
        let size = raw.len() * 36
            + mesh.nodes.capacity() * std::mem::size_of::<Wide>()
            + mesh.packets.capacity() * std::mem::size_of::<Packet>();
        if size <= CACHE_MAX {
            let entry = Cache {
                positions: raw.iter().map(bits).collect(),
                nodes: mesh.nodes.clone(),
                packets: mesh.packets.clone(),
            };
            *PREVIOUS.lock().unwrap_or_else(|e| e.into_inner()) = Some(entry);
        }
        (mesh, false)
    }
    #[cfg(test)]
    pub fn new(raw: &'a [[f32; 24]]) -> Self {
        Self::parallel(raw, 1)
    }
    fn parallel(raw: &'a [[f32; 24]], workers: usize) -> Self {
        let (nodes, order) = build_with(raw, workers);
        let mut packed = Vec::with_capacity(nodes.len() / 3);
        if !nodes.is_empty() {
            pack(&nodes, 0, &mut packed);
        }
        // Packet indices replace primitive offsets only in the CPU tree. The
        // binary hierarchy and triangle permutation exported to OpenGL are unchanged.
        let packet_count = nodes
            .iter()
            .filter(|n| n.right < 0)
            .map(|n| (-n.right as usize).div_ceil(4))
            .sum();
        drop(nodes);
        let mut packets = Vec::with_capacity(packet_count);
        for node in &mut packed {
            for lane in 0..4 {
                let count = node.count[lane];
                if count == 0 || count == u32::MAX {
                    continue;
                }
                let start = node.link[lane] as usize;
                node.link[lane] = packets.len() as u32;
                node.count[lane] = count.div_ceil(4);
                for group in order[start..start + count as usize].chunks(4) {
                    // Padding is degenerate and rejected by the determinant mask.
                    let mut packet = Packet::default();
                    for (i, &index) in group.iter().enumerate() {
                        let r = &raw[index as usize];
                        for dim in 0..3 {
                            packet.a[dim][i] = r[dim];
                            packet.e1[dim][i] = r[dim + 3] - r[dim];
                            packet.e2[dim][i] = r[dim + 6] - r[dim];
                        }
                        packet.indices[i] = index;
                    }
                    packets.push(packet);
                }
            }
        }
        Self {
            nodes: Arc::new(packed),
            packets: Arc::new(packets),
            raw,
        }
    }
    pub fn trace<const ANY: bool>(&self, ray: &Ray, t_min: f32, mut t_max: f32) -> Option<Hit> {
        self.nodes.first()?;
        let mut found = None;
        // At most three pending siblings per collapsed level, max binary depth 48.
        let mut stack = [std::mem::MaybeUninit::<(u32, u32, f32)>::uninit(); 76];
        stack[0].write((0, 0, 0.));
        let mut n = 1;
        'root: while n > 0 {
            n -= 1;
            // SAFETY: every entry in 0..n was initialized before the pop.
            let (mut id, mut count, t) = unsafe { stack[n].assume_init() };
            if t >= t_max {
                continue;
            }
            while count == 0 {
                let node = &self.nodes[id as usize];
                let (mut mask, times) = node.entries(ray, t_min, t_max);
                if mask == 0 {
                    continue 'root;
                }
                let k = mask.trailing_zeros() as usize;
                if mask & (mask - 1) == 0 {
                    if node.count[k] == u32::MAX || times[k] >= t_max {
                        continue 'root;
                    }
                    count = node.count[k];
                    id = node.link[k];
                    continue;
                }
                let base = n;
                while mask != 0 {
                    let k = mask.trailing_zeros() as usize;
                    mask &= mask - 1;
                    if node.count[k] == u32::MAX {
                        continue;
                    }
                    let time = times[k];
                    let mut j = n;
                    // SAFETY: j-1 is below n, which is the initialized prefix.
                    while j > base && unsafe { stack[j - 1].assume_init() }.2 < time {
                        stack[j] = stack[j - 1];
                        j -= 1
                    }
                    stack[j].write((node.link[k], node.count[k], time));
                    n += 1;
                }
                continue 'root;
            }
            let start = id as usize;
            for packet in &self.packets[start..start + count as usize] {
                if let Some(h) = packet.test::<ANY>(ray, t_min, t_max) {
                    if ANY {
                        return Some(h);
                    }
                    t_max = h.t;
                    found = Some(h);
                }
            }
        }
        found
    }
}
