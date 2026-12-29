# SPDX-License-Identifier: GPL-3.0-or-later
"""In-process C ABI. Only Python-owned contiguous arrays cross the boundary."""
import ctypes as C
from functools import lru_cache
from pathlib import Path
import platform
import sys

import numpy as np


@lru_cache(maxsize=1)
def library():
    if platform.machine().lower() not in ('amd64', 'x86_64') or C.sizeof(C.c_void_p) != 8:
        raise RuntimeError("blender-fast-render requires x86-64")
    filename = {'linux': 'libastra.so', 'win32': 'astra.dll'}.get(sys.platform)
    if filename is None:
        raise RuntimeError("blender-fast-render requires Linux or Windows")
    dll = C.CDLL(str(Path(__file__).resolve().parent / 'bin' / filename))
    dll.astra_version.restype = C.c_uint32
    if dll.astra_version() != 0x01000001:
        raise RuntimeError("Mismatched blender-fast-render library. Restart Blender and install the complete v1.0.0 ZIP")
    return dll


def _rows(data, width):
    a = np.require(data, dtype=np.float32, requirements=['C', 'A'])
    if a.ndim != 2 or a.shape[1] != width or not np.isfinite(a).all():
        raise ValueError(f"Expected finite rows of {width} floats")
    return a


def gl_bvh(tri):
    tri = _rows(tri, 24)
    n = len(tri)
    nodes = np.empty((2 * n, 8), dtype=np.float32)
    order = np.empty(n, dtype=np.uint32)
    if n:
        build = library().astra_bvh
        build.argtypes = [C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p]
        build.restype = C.c_size_t
        size = build(tri.ctypes.data, n, nodes.ctypes.data, order.ctypes.data)
        if not 0 < size < 2 * n:
            raise RuntimeError("BVH build failed")
        nodes = nodes[:size]
    return nodes, order


_CALLBACK = C.CFUNCTYPE(C.c_int, C.c_float)


def clear_cache():
    if library.cache_info().currsize:
        fn = library().astra_clear_cache
        fn.argtypes, fn.restype = [], None
        fn()


def prepare(data):
    w, h = data['w'], data['h']
    tri, mat, light = [_rows(data[k], n) for k, n in [('tri', 24), ('mat', 12), ('light', 16)]]
    cam = _rows(np.reshape(data['cam'], (1, 24)), 24)
    uv, tex = data.get('uv'), data.get('tex')
    if tex is None or len(tex) == 0:
        uv = tex = np.empty(0, dtype=np.float32)
    else:
        uv, tex = _rows(uv, 6), _rows(tex, 4)
        if len(uv) != len(tri):
            raise ValueError('blender-fast-render needs one UV row per triangle')
    mode = {'FIXED': 0, 'ADAPTIVE': 1, 'GUIDED': 2}[data.get('sampling', 'FIXED')]
    minimum = int(data.get('min_samples', 4))
    threshold = int(round(float(data.get('noise', .24)) * 1000000))
    fields = [w, h, data['samples'], data['bounces'], data['tile'], data['threads'],
              data['seed'], len(tri), len(mat), len(light), len(tex),
              int(data.get('exact_shadows', False)), mode, minimum, threshold, int(data.get('reuse_bvh',False)) | (int(data.get('incremental',False) and mode == 0)<<1)]
    if any(not 0 <= int(v) <= 0xffffffff for v in fields) or not 0 < w*h <= 268435456:
        raise ValueError("Invalid scene dimensions or render settings")
    config = np.asarray(fields, dtype=np.uint32)
    programs = data.get('programs')
    programs = np.empty((0,8),np.float32) if programs is None or not len(programs) else _rows(programs,8)
    return config,cam,tri,mat,light,uv,tex,programs


def render(data, progress):
    lib = library()
    config,cam,tri,mat,light,uv,tex,programs=prepare(data)
    w,h=data['w'],data['h']
    mode=int(config[12])
    output = np.empty((h, w, 4), dtype=np.float32)
    fn = lib.astra_render
    stats = np.zeros(3, np.uint64)
    fn.argtypes = [C.c_void_p] * 8 + [_CALLBACK, C.c_void_p, C.c_void_p, C.c_size_t]
    fn.restype = C.c_int
    errors = []

    @_CALLBACK
    def check(value):
        try:
            return int(bool(progress(value)))
        except BaseException as exc:
            errors.append(exc)
            return 1

    status = fn(*(a.ctypes.data for a in (config, cam, tri, mat, light, uv, tex, output)), check, stats.ctypes.data, programs.ctypes.data, len(programs))
    if errors:
        raise errors[0]
    if status == 1:
        raise InterruptedError('blender-fast-render CPU render cancelled')
    if status:
        raise RuntimeError(f'blender-fast-render CPU error {status}')
    if not np.isfinite(output).all():
        raise FloatingPointError('blender-fast-render returned invalid pixel values')
    data['stats'] = dict(paths=int(stats[0]), mean_spp=int(stats[0])/(w*h),
                        bvh_us=int(stats[1]), reused=bool(stats[2]))
    if mode==0:
        data['stats'].update(reused_samples=w*h*int(data['samples'])-int(stats[0]))
    print('blender-fast-render CPU stats', data['stats'], flush=True)
    return output
