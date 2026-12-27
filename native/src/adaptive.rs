// SPDX-License-Identifier: GPL-3.0-or-later
//! Optional per-pixel stopping and primary-surface-guided reconstruction.
//! Stopping from observed variance and spatial filtering can both introduce bias.
use crate::{integrator::Scene, math::V, sampling::Stream, tiles::Plan};
use std::sync::atomic::{AtomicBool, Ordering::Relaxed};

// The FFI limits material count to 2^24. The high bit is reserved for
// refractive first hits which can have rare bright contributions.
pub const TRANSMISSION: u32 = 1 << 31;

#[derive(Default, Copy, Clone)]
pub struct Guide {
    pub normal: V,
    pub albedo: V,
    pub depth: f32,
    // 0 is the environment. Store material index + 1 for primary hits.
    pub surface: u32,
}

#[derive(Default, Copy, Clone)]
pub struct Aux {
    guide: Guide,
    error2: f32,
    rgb: V,
    mixed: bool,
    preserve: bool,
}

fn discontinuity(g: Guide, other: Guide) -> bool {
    if g.surface != other.surface {
        return true;
    }
    if g.surface == 0 {
        return false;
    }
    g.normal.dot(other.normal) < 0.962
        || (g.depth - other.depth).abs() > 0.022 * g.depth
        || (g.albedo - other.albedo).abs().max() > 0.12
}

pub fn pixel(
    plan: &Plan,
    scene: &Scene<'_>,
    x: usize,
    y: usize,
    stop: &AtomicBool,
) -> Option<([f32; 4], Aux, u32)> {
    let mut state = Aux::default();
    let mut sum = V::ZERO;
    let mut alpha = 0.0;
    let mut mean = 0.0;
    let mut m2 = 0.0;
    let mut count = 0;
    let mut check_at = plan.minimum;
    loop {
        if count & 255 == 255 && stop.load(Relaxed) {
            return None;
        }
        let stream = Stream::new((y * plan.w + x) as u32, count, plan.seed);
        let mut guide = Guide::default();
        let (rgb, a) = scene.guided(x, y, stream, &mut guide);
        state.preserve |= guide.surface & TRANSMISSION != 0;
        if count == 0 {
            state.guide = guide;
        } else if !state.mixed {
            state.mixed = discontinuity(state.guide, guide);
        }
        sum = sum + rgb;
        alpha += a;
        // Welford variance of luminance. This is a stopping heuristic for the
        // scrambled sequence, not an independent-samples confidence interval.
        count += 1;
        let lum = rgb.lum();
        let delta = lum - mean;
        mean += delta / count as f32;
        m2 += delta * (lum - mean);
        if count == check_at {
            state.error2 = m2.max(0.0) / ((count as f32) * (count - 1).max(1) as f32);
            let goal = plan.noise * (0.14 + mean.abs());
            if count >= plan.samples
                || (!state.preserve
                    && (!state.mixed || count >= plan.minimum * 2)
                    && state.error2 <= goal * goal)
            {
                break;
            }
            check_at = (count * 2).min(plan.samples);
        }
    }
    let weight = 1. / count as f32;
    state.rgb = sum * weight;
    let V(r, g, b) = state.rgb;
    Some(([r, g, b, alpha * weight], state, count))
}

fn smooth(data: &[Aux], i: usize, width: usize, height: usize) -> V {
    let center = data[i];
    // Do not spread foreground radiance across mattes and mixed boundaries.
    if center.preserve || center.mixed || center.guide.surface == 0 || center.error2 <= 1e-12 {
        return center.rgb;
    }
    let x = i % width;
    let y = i / width;
    let mut sum = center.rgb;
    let mut total = 1.0;
    let gaussian = [1.0, 0.64, 0.21];
    let lum = center.rgb.lum();
    for oy in y.saturating_sub(2)..=(y + 2).min(height - 1) {
        for ox in x.saturating_sub(2)..=(x + 2).min(width - 1) {
            let j = oy * width + ox;
            let other = data[j];
            if i == j
                || other.preserve
                || other.mixed
                || other.guide.surface != center.guide.surface
            {
                continue;
            }
            let dn = (1. - center.guide.normal.dot(other.guide.normal)).max(0.);
            let dz = (center.guide.depth - other.guide.depth) / center.guide.depth.max(1e-9);
            let dc = (center.guide.albedo - other.guide.albedo).abs().max();
            if dn > 0.045 || dz.abs() > 0.032 || dc > 0.11 {
                continue;
            }
            let diff = lum - other.rgb.lum();
            let noise2 = (center.error2 + other.error2).max(1e-9);
            let distance =
                dn * 105.0 + dz * dz * 4000. + dc * dc * 125.0 + 0.33 * diff * diff / noise2;
            let w = gaussian[ox.abs_diff(x)] * gaussian[oy.abs_diff(y)] / (1. + distance);
            sum = sum + other.rgb * w;
            total += w;
        }
    }
    sum * (1. / total)
}

pub fn filter(
    aux: &[Aux],
    out: &mut [[f32; 4]],
    plan: &Plan,
    workers: usize,
    progress: Option<crate::tiles::Progress>,
) -> bool {
    // No tile seams. Threads share an immutable full-frame guide, and each
    // owns non-overlapping output rows. Alpha comes from the path samples.
    let band = plan.w * 128;
    for (b, rows) in out.chunks_mut(band).enumerate() {
        let len = rows.len().div_ceil(workers);
        std::thread::scope(|scope| {
            for (p, chunk) in rows.chunks_mut(len).enumerate() {
                scope.spawn(move || {
                    for (k, dst) in chunk.iter_mut().enumerate() {
                        let V(r, g, blue) = smooth(aux, b * band + p * len + k, plan.w, plan.h);
                        dst[..3].copy_from_slice(&[r, g, blue]);
                    }
                });
            }
        });
        if progress.is_some_and(|f| {
            f(0.95 + 0.05 * ((b + 1) * band).min(aux.len()) as f32 / aux.len() as f32) != 0
        }) {
            return false;
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn respects_boundaries_and_reduces_noise() {
        let mut a = vec![
            Aux {
                guide: Guide {
                    normal: V(0., 0., 1.),
                    albedo: V::ONE,
                    depth: 1.,
                    surface: 1
                },
                error2: 1.,
                rgb: V::ONE,
                preserve: false,
                mixed: false
            };
            25
        ];
        a[12].rgb = V::ONE * 2.;
        let base = smooth(&a, 12, 5, 5);
        assert!(base.0 > 1. && base.0 < 1.3);
        a[11].guide.surface = 2;
        a[13].mixed = true;
        a[7].guide.depth = 5.;
        let safe = smooth(&a, 12, 5, 5);
        for i in [11, 13, 7] {
            a[i].rgb = V::ONE * 42.;
        }
        assert_eq!(safe, smooth(&a, 12, 5, 5));
        a[12].preserve = true;
        assert_eq!(a[12].rgb, smooth(&a, 12, 5, 5));
        a[12].preserve = false;
        a[12].mixed = true;
        assert_eq!(a[12].rgb, smooth(&a, 12, 5, 5));
    }
}
