// SPDX-License-Identifier: GPL-3.0-or-later
use std::ops::*;
#[repr(C)]
#[derive(Clone, Copy, Default, Debug, PartialEq)]
pub struct V(pub f32, pub f32, pub f32);
impl V {
    pub const ZERO: V = V(0., 0., 0.);
    pub const ONE: V = V(1., 1., 1.);
    pub fn of(s: &[f32]) -> V {
        V(s[0], s[1], s[2])
    }
    pub fn axis(self, k: usize) -> f32 {
        match k {
            0 => self.0,
            1 => self.1,
            _ => self.2,
        }
    }
    pub fn dot(self, v: V) -> f32 {
        self.0 * v.0 + self.1 * v.1 + self.2 * v.2
    }
    pub fn cross(self, v: V) -> V {
        V(
            self.1 * v.2 - self.2 * v.1,
            self.2 * v.0 - self.0 * v.2,
            self.0 * v.1 - self.1 * v.0,
        )
    }
    pub fn length(self) -> f32 {
        self.dot(self).sqrt()
    }
    pub fn unit(self) -> V {
        self * (1. / self.length().max(1e-20))
    }
    pub fn max(self) -> f32 {
        max(max(self.0, self.1), self.2)
    }
    pub fn low(self, v: V) -> V {
        V(min(self.0, v.0), min(self.1, v.1), min(self.2, v.2))
    }
    pub fn high(self, v: V) -> V {
        V(max(self.0, v.0), max(self.1, v.1), max(self.2, v.2))
    }
    pub fn abs(self) -> V {
        V(self.0.abs(), self.1.abs(), self.2.abs())
    }
    pub fn lum(self) -> f32 {
        self.dot(V(0.2126, 0.7152, 0.0722))
    }
}
pub fn min(a: f32, b: f32) -> f32 {
    if a < b {
        a
    } else {
        b
    }
}
pub fn max(a: f32, b: f32) -> f32 {
    if a > b {
        a
    } else {
        b
    }
}
impl Add for V {
    type Output = Self;
    fn add(self, v: Self) -> Self {
        V(self.0 + v.0, self.1 + v.1, self.2 + v.2)
    }
}
impl Sub for V {
    type Output = Self;
    fn sub(self, v: Self) -> Self {
        V(self.0 - v.0, self.1 - v.1, self.2 - v.2)
    }
}
impl Mul for V {
    type Output = Self;
    fn mul(self, v: Self) -> Self {
        V(self.0 * v.0, self.1 * v.1, self.2 * v.2)
    }
}
impl Mul<f32> for V {
    type Output = Self;
    fn mul(self, t: f32) -> Self {
        V(self.0 * t, self.1 * t, self.2 * t)
    }
}
impl Neg for V {
    type Output = Self;
    fn neg(self) -> Self {
        V(-self.0, -self.1, -self.2)
    }
}
