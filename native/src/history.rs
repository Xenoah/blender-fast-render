// SPDX-License-Identifier: GPL-3.0-or-later
//! Bounded, transactional reuse for deterministic CPU sampling.
//! All input bits must match except materials and an increasing sample count.
//! The first divergence caused by a material edit must occur at a previously
//! visited surface. Shadow intersections are purely geometric in this renderer.
use std::sync::Mutex;

const LIMIT: usize = 256 * 1024 * 1024;
static STATE: Mutex<(u64, Option<Frame>)> = Mutex::new((0, None));

pub fn clear() {
    let mut state = STATE.lock().unwrap_or_else(|e| e.into_inner());
    state.0 = state.0.wrapping_add(1);
    state.1 = None;
}

#[derive(Default, Copy, Clone)]
pub struct Pixel {
    // Store the exact running sums. Rounded averages cannot resume a sequence.
    pub sum: [f32; 4],
    pub seen: u64,
}

pub fn bit(id: usize) -> u64 {
    // Collisions can only cause extra work, never a missed invalidation.
    1 << (id & 63)
}

pub struct Inputs<'a> {
    pub config: [u32; 16],
    pub camera: &'a [f32; 24],
    pub tri: &'a [[f32; 24]],
    pub lights: &'a [[f32; 16]],
    pub uv: &'a [[f32; 6]],
    pub atlas: &'a [[f32; 4]],
    pub programs: &'a [[f32; 8]],
    pub materials: &'a [[f32; 12]],
}

pub struct Frame {
    serial: u64,
    key: Vec<u8>,
    materials: Vec<[f32; 12]>,
    pub samples: u32,
    pub changed: u64,
    pub tiles: Vec<Mutex<Vec<Pixel>>>,
}

fn bytes<const N: usize>(rows: &[[f32; N]]) -> &[u8] {
    // SAFETY: f32 arrays have no padding. Borrow only for the input lifetime.
    unsafe { std::slice::from_raw_parts(rows.as_ptr().cast(), std::mem::size_of_val(rows)) }
}

impl Frame {
    pub fn start(input: Inputs<'_>) -> Option<Self> {
        let mut cfg = input.config;
        let (w, h, tile) = (cfg[0] as usize, cfg[1] as usize, cfg[4] as usize);
        let count = w.div_ceil(tile) * h.div_ceil(tile);
        let spp = cfg[2];
        for i in [2, 5, 13, 14, 15] {
            cfg[i] = 0; // spp checked separately, worker count and non-radiometric options
        }
        let settings = cfg.map(u32::to_ne_bytes);
        let parts = [
            settings.as_flattened(),
            bytes(std::slice::from_ref(input.camera)),
            bytes(input.tri),
            bytes(input.lights),
            bytes(input.uv),
            bytes(input.atlas),
            bytes(input.programs),
        ];
        let size: usize = parts.iter().map(|p| p.len()).sum();
        let cost = size
            + std::mem::size_of_val(input.materials)
            + w * h * std::mem::size_of::<Pixel>()
            + count * (std::mem::size_of::<Mutex<Vec<Pixel>>>() + 32);
        if cost > LIMIT {
            clear();
            return None;
        }
        let (serial, mut old) = {
            let mut state = STATE.lock().unwrap_or_else(|e| e.into_inner());
            state.0 = state.0.wrapping_add(1);
            (state.0, state.1.take())
        };
        if let Some(frame) = &mut old {
            let mut offset = 0;
            if frame.samples <= spp
                && frame.key.len() == size
                && parts.iter().all(|p| {
                    let start = offset;
                    offset += p.len();
                    &frame.key[start..offset] == *p
                })
            {
                frame.changed = 0;
                for (id, (a, b)) in frame.materials.iter_mut().zip(input.materials).enumerate() {
                    if a.map(f32::to_bits) != b.map(f32::to_bits) {
                        frame.changed |= bit(id);
                        *a = *b;
                    }
                }
                frame.serial = serial;
                return old;
            }
        }
        drop(old);
        let mut key = Vec::new();
        key.try_reserve_exact(size).ok()?;
        for p in parts {
            key.extend_from_slice(p);
        }
        let mut tiles = Vec::new();
        tiles.try_reserve_exact(count).ok()?;
        tiles.resize_with(count, Mutex::default);
        Some(Self {
            serial,
            key,
            materials: input.materials.to_vec(),
            samples: 0,
            changed: 0,
            tiles,
        })
    }

    pub fn commit(mut self, samples: u32) {
        self.samples = samples;
        let mut state = STATE.lock().unwrap_or_else(|e| e.into_inner());
        if state.0 == self.serial {
            state.1 = Some(self);
        }
    }
}
