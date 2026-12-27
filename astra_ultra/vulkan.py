# SPDX-License-Identifier: GPL-3.0-or-later
"""Synchronous Vulkan ray-query entry point. No fallback in this module."""
import ctypes as C

import numpy as np
from . import cpu


class _Info(C.Structure):
    _fields_ = [('name', C.c_char * 256), ('uuid', C.c_ubyte * 16)] + [
        (n, C.c_uint32) for n in ('vendor', 'device', 'driver', 'type', 'api', 'storage')]


def info(nvidia=False):
    result = _Info()
    error = C.create_string_buffer(1024)
    fn = cpu.library().astra_vk_probe
    fn.argtypes = [C.c_uint32, C.POINTER(_Info), C.c_void_p]
    fn.restype = C.c_int
    if fn(int(nvidia), C.byref(result), error):
        raise RuntimeError(error.value.decode('utf8', 'replace'))
    name = result.name.decode('utf8', 'replace')
    software = result.type == 4 or any(k in name.lower() for k in
                                     ('llvmpipe', 'lavapipe', 'swiftshader', 'software'))
    if nvidia and software:
        raise RuntimeError("NVIDIA RTX hardware required")
    return dict(name=name, uuid=bytes(result.uuid).hex(), vendor=result.vendor,
                device=result.device, driver=result.driver, software=software,
                api=f'{(result.api >> 22) & 127}.{(result.api >> 12) & 1023}.{result.api & 4095}',
                max_storage_buffer_range=result.storage)


def label(device):
    return (('Software CPU | ' if device['software'] else '') + device['name']
            + ' | Vulkan ' + device['api'] + ' | KHR ray query')


def probe(nvidia=False):
    try:
        return True, label(info(nvidia))
    except (RuntimeError, OSError, AttributeError) as exc:
        return False, str(exc)


def trace(data, progress, device, *, nvidia=False, history=None, jitter=(0., 0.), mode=0):
    """Return bottom-up RGBA, non-inverted depth and top-left motion in an H×W×8 buffer."""
    w, h = data['w'], data['h']
    tri, mat, light = [cpu._rows(data[key], n) for key, n in
                       [('tri', 24), ('mat', 12), ('light', 16)]]
    uv, tex = data.get('uv'), data.get('tex')
    if tex is None or len(tex) == 0:
        uv = tex = np.empty(0, dtype=np.float32)
    else:
        uv, tex = cpu._rows(uv, 6), cpu._rows(tex, 4)
        if len(uv) != len(tri):
            raise ValueError("UV count does not match the triangulated scene")
    if history is None:
        history = np.tile(np.reshape(data['cam'], 24), 2)
    history = np.require(history, dtype=np.float32, requirements=['C', 'A']).ravel()
    jitter = np.require(jitter, dtype=np.float32, requirements=['C', 'A']).reshape(2)
    if (mode not in (0, 1, 2) or history.size != 48 + (9 * len(tri) if mode == 2 else 0)
            or not np.isfinite(history).all() or not np.all(np.abs(jitter) <= .5)):
        raise ValueError("Invalid Vulkan frame history or jitter")
    key = (C.c_ubyte * 16).from_buffer_copy(bytes.fromhex(device['uuid']))
    fields = [w, h, data['samples'], data['bounces'], data['seed'], len(tri), len(mat),
              len(light), len(tex), mode, int(nvidia)]
    if any(int(v) != v or not 0 <= v <= 0x7fffffff for v in fields) or not 0 < w*h <= 268435456:
        raise ValueError("Invalid scene dimensions or settings")
    cfg = np.asarray(fields, dtype=np.uint32)
    output = np.empty((h, w, 8), dtype=np.float32)
    fn = cpu.library().astra_vk_render
    fn.argtypes = [C.c_void_p] * 10 + [cpu._CALLBACK, C.c_void_p]
    fn.restype = C.c_int
    error = C.create_string_buffer(1024)
    exceptions = []

    @cpu._CALLBACK
    def tick(ratio):
        try:
            return int(bool(progress(ratio)))
        except BaseException as exc:
            exceptions.append(exc)
            return 1

    arrays = (jitter, tri, mat, light, uv, tex, history, output)
    status = fn(cfg.ctypes.data, key, *(a.ctypes.data for a in arrays), tick, error)
    if exceptions:
        raise exceptions[0]
    if status == 1:
        raise InterruptedError('Vulkan render cancelled')
    if status:
        raise RuntimeError(error.value.decode('utf8', 'replace'))
    if not np.isfinite(output).all():
        raise FloatingPointError('Invalid Vulkan radiance, depth or motion')
    if not history[15] and not np.allclose(output[:, :, 3], 1.0, atol=1.e-6):
        raise RuntimeError('Incomplete opaque Vulkan frame')
    if not history[15]:
        output[:, :, 3] = 1.
    return output


def render(data, progress, nvidia=False):
    device = info(nvidia)
    print("Astra Vulkan:", label(device), device['uuid'], flush=True)
    result = trace(data, progress, device, nvidia=nvidia)
    return np.ascontiguousarray(result[:, :, :4])


def render_dlss(scene, data, progress):
    """Only the optional NGX adapter may reconstruct or return a larger image."""
    from . import dlss, temporal
    device = info(nvidia=True)
    w, h = data['w'], data['h']
    if data['cam'][15]:
        raise RuntimeError("Disable Film Transparent for DLSS SR")
    ok, why = dlss.probe(device['uuid'], w, h)
    if not ok:
        raise RuntimeError(why)
    low = dict(data, w=w // 2, h=h // 2, cam=data['cam'].copy())
    low['cam'][8:11] *= 2.
    low['cam'][12:15] *= 2.
    history, jitter, mode, commit = temporal.prepare(scene, low)
    print("Astra DLSS SR input", device['uuid'], low['w'], low['h'], jitter, mode, flush=True)
    aux = trace(low, lambda f: progress(.9 * f), device, nvidia=True,
                history=history, jitter=jitter, mode=mode)[::-1]
    if progress(.9):
        raise InterruptedError('Cancelled before DLSS SR')
    high = dlss.render(aux[:, :, :4], aux[:, :, 4], aux[:, :, 5:7],
                       device['uuid'], jitter, w, h, reset=mode == 1)
    if progress(1.):
        raise InterruptedError('Cancelled after DLSS SR')
    return np.ascontiguousarray(high[::-1]), commit
