// SPDX-License-Identifier: GPL-3.0-or-later
use crate::math::*;

/// Two digital (0,2)-sequence coordinates with independent prefix-preserving
/// scrambles per dimension and pixel. Pixel keys never depend on the tile.
fn hash(mut x: u32) -> u32 {
    x ^= x >> 16;
    x = x.wrapping_mul(0x7feb352d);
    x ^= x >> 15;
    x = x.wrapping_mul(0x846ca68b);
    x ^ (x >> 16)
}
fn scramble(mut x: u32, k: u32) -> f32 {
    x = x.wrapping_add(k);
    x ^= x.wrapping_mul(0xa812f9b4);
    x = x.wrapping_mul(k | 1);
    x ^= x.wrapping_mul(0x1c638d52);
    ((x.reverse_bits() >> 8) as f32 + 0.5) * (1. / 16777216.)
}
pub struct Stream {
    key: u32,
    x: u32,
    y: u32,
}
impl Stream {
    pub fn new(px: u32, s: u32, seed: u32) -> Self {
        let mut y = s;
        for step in [1, 2, 4, 8, 16] {
            y ^= y >> step
                & match step {
                    1 => 0x55555555,
                    2 => 0x33333333,
                    4 => 0x0f0f0f0f,
                    8 => 0x00ff00ff,
                    _ => 0x0000ffff,
                };
        }
        Self {
            key: hash(px ^ hash(seed)),
            x: s,
            y,
        }
    }
    pub fn shadow_stream(&self) -> Self {
        Self {
            key: hash(self.key ^ 0xcf6dba47),
            x: self.x,
            y: self.y,
        }
    }
    pub fn scalar(&mut self) -> f32 {
        self.key = self.key.wrapping_add(0x9e3779b9);
        ((hash(self.key ^ self.x.wrapping_mul(0x6ef692d1)) >> 8) as f32 + 0.5) * (1. / 16777216.)
    }
    pub fn pair(&mut self) -> (f32, f32) {
        self.key = self.key.wrapping_add(0x9e3779b9);
        let a = scramble(self.x, hash(self.key));
        self.key = self.key.wrapping_add(0x9e3779b9);
        (a, scramble(self.y, hash(self.key)))
    }
}
pub struct Frame {
    pub x: V,
    pub y: V,
    pub z: V,
}
impl Frame {
    pub fn new(n: V) -> Self {
        let t = if n.2.abs() < 0.995 {
            V(-n.1, n.0, 0.)
        } else {
            V(0., -n.2, n.1)
        };
        let x = t.unit();
        Self {
            x,
            y: n.cross(x),
            z: n,
        }
    }
    pub fn world(&self, v: V) -> V {
        self.x * v.0 + self.y * v.1 + self.z * v.2
    }
    pub fn local(&self, v: V) -> V {
        V(v.dot(self.x), v.dot(self.y), v.dot(self.z))
    }
}
pub fn disk((u, v): (f32, f32)) -> V {
    let (s, c) = (std::f32::consts::TAU * v).sin_cos();
    let r = u.sqrt();
    V(c * r, s * r, (1. - u).sqrt())
}
