# SPDX-License-Identifier: GPL-3.0-or-later
"""One independent Rust renderer per Rendered viewport. Blender owns all UI work."""
import ctypes as C
from functools import lru_cache
from itertools import count
import time
import traceback
import weakref

from mathutils import Vector
import numpy as np

from . import cpu, export

_active = weakref.WeakSet()
_serial = count(1)
_last = {}


def diagnostics():
    """A copy of the last drawn view's counters. No Blender objects retained."""
    return dict(_last)


def shutdown():
    for view in list(_active):
        view.close()
    _last.clear()


@lru_cache(maxsize=1)
def _library():
    lib = cpu.library()
    ptr = C.c_void_p
    lib.astra_view_create.argtypes = []
    lib.astra_view_create.restype = ptr
    lib.astra_view_scene.argtypes = [ptr]*8 + [C.c_size_t]
    lib.astra_view_start.argtypes = [ptr]*2 + [C.c_uint32]*5
    lib.astra_view_poll.argtypes = [ptr, ptr, C.c_size_t]
    lib.astra_view_free.argtypes = [ptr]
    lib.astra_view_free.restype = None
    for fn in (lib.astra_view_scene, lib.astra_view_start, lib.astra_view_poll):
        fn.restype = C.c_int
    return lib


def _camera(context, scene, w, h, background):
    region, space = context.region_data, context.space_data
    view = region.view_matrix.inverted()
    projection = region.window_matrix.inverted()
    rotation = view.to_3x3()
    origin = view.translation.copy()
    forward = rotation @ Vector((0., 0., -1.))
    ortho = not region.is_perspective

    def corner(x, y):
        point = projection @ Vector((x, y, 0., 1.))
        p = point.to_3d() / point.w
        if ortho:
            p.z = 0.
        else:
            p /= abs(p.z)
        return rotation @ p

    bl, br, tl = corner(-1., -1.), corner(1., -1.), corner(-1., 1.)
    camera = space.camera if region.view_perspective == 'CAMERA' else None
    if camera and camera.type == 'CAMERA':
        near, far = camera.data.clip_start, camera.data.clip_end
    elif ortho:
        # Free orthographic views can include points behind the view origin.
        near, far = 0., 2.*space.clip_end
        origin -= forward*space.clip_end
    else:
        near, far = space.clip_start, space.clip_end
    return np.array([*origin, ortho, *bl, near, *((br-bl)/w), far,
                     *((tl-bl)/h), scene.render.film_transparent,
                     *background, 0., *forward, 0.], np.float32)


def _texture(pixels, settings):
    import gpu
    h, w, _ = pixels.shape
    # Rendered viewports already convert the framebuffer to display space.
    # Keep values scene-linear here to avoid applying sRGB twice.
    if settings.exposure != 0.:
        pixels[:, :, :3] *= 2.**settings.exposure
    if settings.gamma > 0. and settings.gamma != 1.:
        pixels[:, :, :3] = np.maximum(pixels[:, :, :3], 0.)**(1./settings.gamma)
    buf = gpu.types.Buffer('FLOAT', pixels.size, pixels.ravel())
    return gpu.types.GPUTexture((w, h), format='RGBA16F', data=buf)


class Preview:
    def __init__(self):
        self.handle = self.texture = self.key = None
        self.dirty = True
        self.failed = False
        self.state = dict(device='CPU', serial=0, draws=0, frames=0, samples=0,
                          size=(0, 0), error='', last_rgb=None, uploads=0)
        _active.add(self)

    def close(self):
        if self.handle:
            self.lib.astra_view_free(self.handle)
            self.handle = None
        self.texture = self.key = None
        self.dirty = True

    def __del__(self):
        self.close()

    def invalidate(self):
        self.dirty = True
        self.failed = False

    def draw(self, engine, context, depsgraph):
        if self.failed:
            return
        self.state['draws'] += 1
        try:
            self._draw(engine, context, depsgraph)
        except Exception as exc:
            self.failed = True
            self.state['error'] = str(exc) or type(exc).__name__
            traceback.print_exc()
            self.close()
            engine.update_stats("blender-fast-render", self.state['error'])
        finally:
            _last.update(self.state)

    def _draw(self, engine, context, depsgraph):
        import gpu
        from gpu_extras.presets import draw_texture_2d

        if not self.handle:
            self.lib = _library()
            self.handle = self.lib.astra_view_create()
            if not self.handle:
                raise RuntimeError('Could not start CPU preview worker')
        scene = depsgraph.scene_eval
        a = scene.astra
        rw, rh = context.region.width, context.region.height
        if not rw or not rh:
            return
        rv = context.region_data
        key = (tuple(tuple(row) for row in rv.perspective_matrix), rw, rh,
               scene.frame_current, a.preview_width, a.preview_samples,
               a.preview_bounces, a.seed)
        changed = self.dirty or self.key != key
        # During a continuous drag allow one low-res pass to finish.
        # Otherwise each navigation event could cancel every single frame.
        if (changed and not self.dirty and self.coarse and not self.state['samples']
                and time.monotonic()-self.changed < .20):
            changed = False
        if changed:
            self.key = key
            self.changed = time.monotonic()
            self.coarse = a.preview_width > 224 and max(rw,rh) > 224
            if self.dirty:
                self.background = export._world(scene.world, set())
                camera = _camera(context, scene, rw, rh, self.background)
                data, warnings = export.collect(depsgraph, rw, rh, camera=camera)
                data['exact_shadows'] = a.exact_shadows
                cfg, _, tri, mat, lights, uv, tex, programs = cpu.prepare(data)
                code = self.lib.astra_view_scene(self.handle, *(arr.ctypes.data for arr in
                    (cfg, tri, mat, lights, uv, tex, programs)), len(programs))
                if code:
                    raise RuntimeError(f'Preview scene error {code}')
                self.state['uploads'] += 1
                self.state['warnings'] = sorted(warnings)
                self.dirty = False

        refine = (not changed and self.coarse and self.state['samples']
                  and time.monotonic()-self.changed > .10)
        if changed or refine:
            if refine:
                self.coarse = False
            scale = min(1., (224 if self.coarse else a.preview_width)/max(rw, rh))
            w, h = max(1, round(rw*scale)), max(1, round(rh*scale))
            self.target = 1 if self.coarse else a.preview_samples
            cam = _camera(context, scene, w, h, self.background)
            self.pixels = np.empty((h, w, 4), dtype=np.float32)
            code = self.lib.astra_view_start(self.handle, cam.ctypes.data, w, h,
                                            self.target, a.preview_bounces, a.seed)
            if code:
                raise RuntimeError(f'Preview camera error {code}')
            self.state.update(serial=next(_serial), samples=0, size=(w,h),
                              last_rgb=None, error='')
        if self.state['samples'] < self.target:
            w,h = self.state['size']
            done = self.lib.astra_view_poll(self.handle, self.pixels.ctypes.data, w*h)
            if done < 0:
                raise RuntimeError(f'Preview worker error {done}')
            if done:
                self.state.update(samples=done, frames=self.state['frames']+1,
                                  last_rgb=tuple(map(float, self.pixels[h//2,w//2,:3])))
                self.texture = _texture(self.pixels, scene.view_settings)
        if self.texture is not None:
            old = gpu.state.blend_get()
            try:
                gpu.state.blend_set('ALPHA_PREMULT')
                draw_texture_2d(self.texture, (0, 0), rw, rh)
            finally:
                gpu.state.blend_set(old)
        if self.coarse or self.state['samples'] < self.target:
            engine.tag_redraw()
