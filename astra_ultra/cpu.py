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
        raise RuntimeError("Astra requires x86-64")
    filename = {'linux': 'libastra.so', 'win32': 'astra.dll'}.get(sys.platform)
    if filename is None:
        raise RuntimeError("Astra requires Linux or Windows")
    dll = C.CDLL(str(Path(__file__).resolve().parent / 'bin' / filename))
    dll.astra_version.restype = C.c_uint32
    if dll.astra_version() != 0x060300:
        raise RuntimeError("Mismatched Astra library. Reinstall the complete Blender add-on")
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
