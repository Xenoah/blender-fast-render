// SPDX-License-Identifier: GPL-3.0-or-later
use crate::{integrator::Scene, math::V, sampling::Stream};
use std::{
    sync::{
        atomic::{AtomicBool, AtomicUsize, Ordering::Relaxed},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};

pub struct Plan {
    pub w: usize,
    pub h: usize,
    pub tile: usize,
    pub threads: usize,
    pub samples: u32,
    pub seed: u32,
    pub mode: u32,
    pub minimum: u32,
    pub noise: f32,
}
pub type Progress = extern "C" fn(f32) -> i32;
impl Plan {
    pub fn render(
        &self,
        scene: &Scene,
        output: &mut [[f32; 4]],
        progress: Option<Progress>,
        saved: Option<&crate::history::Frame>,
    ) -> Option<u64> {
        let guided = self.mode == 2;
        let mut guides = if guided {
            vec![crate::adaptive::Aux::default(); output.len()]
        } else {
            vec![]
        };
        let mut paths = 0u64;
        let nx = self.w.div_ceil(self.tile);
        let total = nx * self.h.div_ceil(self.tile);
        let next = AtomicUsize::new(0);
        let stop = AtomicBool::new(false);
        let workers = self.threads.min(total);
        let (tx, rx) = mpsc::sync_channel(workers);
        let ok = thread::scope(|scope| {
            for _ in 0..workers {
                let send = tx.clone();
                let next = &next;
                let stop = &stop;
                scope.spawn(move || loop {
                    let id = next.fetch_add(1, Relaxed);
                    if id >= total {
                        return;
                    }
                    let x0 = id % nx * self.tile;
                    let y0 = id / nx * self.tile;
                    let tw = self.tile.min(self.w - x0);
                    let th = self.tile.min(self.h - y0);
                    let mut pixels = Vec::with_capacity(tw * th);
                    let mut aux = if guided {
                        Vec::with_capacity(tw * th)
                    } else {
                        vec![]
                    };
                    // Each worker exclusively owns one tile. No lock is held
                    // during a Blender callback or while sending a completed tile.
                    let mut memo = saved.map(|frame| {
                        let mut tile = frame.tiles[id].lock().unwrap_or_else(|e| e.into_inner());
                        if tile.is_empty() {
                            tile.resize(tw * th, crate::history::Pixel::default());
                        }
                        tile
                    });
                    let mut traced = 0u64;
                    for y in y0..y0 + th {
                        if stop.load(Relaxed) {
                            return;
                        }
                        for x in x0..x0 + tw {
                            if self.mode != 0 {
                                let Some((value, guide, n)) =
                                    crate::adaptive::pixel(self, scene, x, y, stop)
                                else {
                                    return;
                                };
                                pixels.push(value);
                                if guided {
                                    aux.push(guide);
                                }
                                traced += u64::from(n);
                                continue;
                            }
                            let mut first = 0;
                            let mut sum = V::ZERO;
                            let mut alpha = 0.;
                            let mut seen = 0;
                            let prev = memo.as_mut().map(|tile| &mut tile[pixels.len()]);
                            if let (Some(frame), Some(p)) = (saved, prev.as_ref()) {
                                if frame.changed & p.seen == 0 {
                                    first = frame.samples;
                                    sum = V::of(&p.sum);
                                    alpha = p.sum[3];
                                    seen = p.seen;
                                }
                            }
                            traced += u64::from(self.samples - first);
                            for s in first..self.samples {
                                if s & 255 == 255 && stop.load(Relaxed) {
                                    return;
                                }
                                let stream = Stream::new((y * self.w + x) as u32, s, self.seed);
                                let (rgb, a) = if saved.is_some() {
                                    scene.tracked(x, y, stream, &mut seen)
                                } else {
                                    scene.sample(x, y, stream)
                                };
                                sum = sum + rgb;
                                alpha += a;
                            }
                            if let Some(p) = prev {
                                p.sum = [sum.0, sum.1, sum.2, alpha];
                                p.seen = seen;
                            }
                            let weight = 1. / self.samples as f32;
                            let V(r, g, b) = sum * weight;
                            pixels.push([r, g, b, alpha * weight]);
                        }
                    }
                    drop(memo);
                    if send.send((x0, y0, tw, pixels, aux, traced)).is_err() {
                        return;
                    }
                });
            }
            drop(tx);
            let mut done = 0;
            let mut last = Instant::now();
            while done < total {
                match rx.recv_timeout(Duration::from_millis(75)) {
                    Ok((x, y, tw, buf, aux, traced)) => {
                        paths += traced;
                        for (row, p) in buf.chunks_exact(tw).enumerate() {
                            let a = (y + row) * self.w + x;
                            output[a..a + tw].copy_from_slice(p);
                            if guided {
                                guides[a..a + tw].copy_from_slice(&aux[row * tw..(row + 1) * tw]);
                            }
                        }
                        done += 1;
                    }
                    Err(mpsc::RecvTimeoutError::Timeout) => (),
                    Err(_) => return false,
                }
                if last.elapsed() >= Duration::from_millis(75) || done == total {
                    if progress.is_some_and(|f| {
                        f((if guided { 0.95 } else { 1.0 }) * done as f32 / total as f32) != 0
                    }) {
                        stop.store(true, Relaxed);
                        drop(rx);
                        return false;
                    }
                    last = Instant::now();
                }
            }
            true
        });
        if !ok || (guided && !crate::adaptive::filter(&guides, output, self, workers, progress)) {
            return None;
        }
        Some(paths)
    }
}
