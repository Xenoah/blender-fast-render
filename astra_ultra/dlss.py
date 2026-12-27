# SPDX-License-Identifier: GPL-3.0-or-later
"""Private, optional NGX bridge. No software fallback. Input rows start at the top."""
import atexit
import ctypes as C
from functools import lru_cache
import math
import os
from pathlib import Path
import re
import sys
from threading import RLock

import numpy as np


_BIN = Path(__file__).resolve().parent / "bin"
_LOCK = RLock()
_session = None
_ABI = 0x00010000


def _runtime():
    """Require a local, explicit feature installation. Never search PATH or cwd."""
    names = {"win32": ("astra_ngx.dll", r"nvngx_dlss\.dll"),
             "linux": ("astra_ngx.so", r"libnvidia-ngx-dlss\.so(?:\.[0-9]+)*")}
    if sys.platform not in names or C.sizeof(C.c_void_p) != 8:
        raise RuntimeError("NGX requires a supported 64-bit platform")
    file, pattern = names[sys.platform]
    adapter, feature = _BIN / file, _BIN / "ngx"
    if not adapter.is_file() or adapter.resolve() != adapter:
        raise RuntimeError(f"DLSS unavailable: optional bin/{file} missing or symlinked")
    if not feature.is_dir() or feature.resolve() != feature or not any(
            re.fullmatch(pattern, f.name) and f.is_file() and f.resolve() == f
            for f in feature.iterdir()):
        raise RuntimeError("DLSS unavailable: official SR runtime missing in bin/ngx")
    return adapter, feature


@lru_cache(maxsize=1)
def _load():
    path, feature = _runtime()
    lib = C.CDLL(str(path))
    lib.astra_ngx_abi.argtypes = []
    lib.astra_ngx_abi.restype = C.c_uint32
    if lib.astra_ngx_abi() != _ABI:
        raise RuntimeError("Incompatible Astra NGX adapter ABI")
    p, u, f = C.c_void_p, C.c_uint32, C.c_float
    lib.astra_ngx_open.argtypes = [p, u, u, C.c_wchar_p, C.c_wchar_p, p, u]
    lib.astra_ngx_open.restype = p
    lib.astra_ngx_eval.argtypes = [p, p, p, p, p, f, f, u, p, u]
    lib.astra_ngx_eval.restype = C.c_int
    lib.astra_ngx_close.argtypes = [p]
    lib.astra_ngx_close.restype = None
    cache = Path(os.environ.get("LOCALAPPDATA" if sys.platform == "win32" else "XDG_CACHE_HOME",
                                Path.home() / ".cache")) / "AstraUltra" / "NGX"
    if not cache.is_absolute():
        raise RuntimeError("NGX requires an absolute cache path")
    cache.mkdir(parents=True, exist_ok=True)
    return lib, str(feature), str(cache)


def _key(uuid, width, height, any_gpu=False):
    if uuid is None and any_gpu:
        device = None
    elif isinstance(uuid, str) and re.fullmatch(r"[0-9a-fA-F]{32}", uuid) and int(uuid, 16):
        device = bytes.fromhex(uuid)
    else:
        raise ValueError("Expected 32 hexadecimal digits of Vulkan deviceUUID")
    if not all(type(d) is int and 2 <= d <= 16384 and d % 2 == 0 for d in (width, height)):
        raise ValueError("DLSS Performance requires even output dimensions from 2 to 16384")
    return device, width, height


def shutdown():
    """Release the process-local feature and device before Blender unloads the add-on."""
    global _session
    with _LOCK:
        if _session is not None:
            _, lib, handle, _ = _session
            _session = None
            lib.astra_ngx_close(handle)


def _open(key):
    global _session
    if _session is not None and _session[0] == key:
        return _session
    shutdown()
    lib, feature, cache = _load()
    msg = C.create_string_buffer(1024)
    handle = lib.astra_ngx_open(*key, feature, cache, msg, len(msg))
    if not handle:
        raise RuntimeError(msg.value.decode("utf-8", "replace") or "NGX creation failed")
    _session = (key, lib, handle, False)
    return _session


def probe(uuid=None, width=1920, height=1080):
    """Check actual NGX feature creation. Without a UUID use the first NVIDIA device."""
    try:
        with _LOCK:
            _open(_key(uuid, width, height, any_gpu=True))
        return True, f"NGX DLSS SR Performance created for {width}x{height}"
    except (OSError, ValueError, RuntimeError, AttributeError, TypeError) as error:
        return False, str(error)


def _prepare(rgba, depth, motion, jitter, w, h):
    for label, data, shape in (("color", rgba, (h, w, 4)), ("depth", depth, (h, w)),
                               ("motion", motion, (h, w, 2))):
        if not isinstance(data, np.ndarray) or data.dtype != np.float32 or data.shape != shape:
            raise ValueError(f"NGX {label} must be float32 {shape}")
        if not np.isfinite(data).all() or np.abs(data).max() > 65504:
            raise ValueError(f"NGX {label} nonfinite or exceeds FP16 range")
    if not (rgba[:, :, 3] == 1).all():
        raise ValueError("DLSS SR currently requires opaque color")
    if depth.min() < 0 or depth.max() > 1:
        raise ValueError("Expected non-inverted projection depth in [0, 1]")
    j = tuple(float(x) for x in jitter)
    if len(j) != 2 or any(not math.isfinite(x) or abs(x) > 0.5 for x in j):
        raise ValueError("Expected two jitter offsets in [-0.5, 0.5] input pixels")
    return (np.ascontiguousarray(rgba, dtype=np.float16), np.ascontiguousarray(depth),
            np.ascontiguousarray(motion, dtype=np.float16)), j


def render(rgba, depth, motion, uuid, jitter, width, height, reset=True):
    """Top-down input/output. Motion points from current to previous in input pixels."""
    global _session
    with _LOCK:
        try:
            key = _key(uuid, width, height)
            inputs, j = _prepare(rgba, depth, motion, jitter, width // 2, height // 2)
            _, lib, handle, valid = _open(key)
            output = np.full((height, width, 4), np.nan, dtype=np.float16)
            msg = C.create_string_buffer(1024)
            ok = lib.astra_ngx_eval(handle, *(a.ctypes.data for a in inputs), output.ctypes.data,
                                     *j, int(bool(reset) or not valid), msg, len(msg))
            if ok != 1 or not np.isfinite(output[:, :, :3]).all():
                raise RuntimeError(msg.value.decode("utf-8", "replace") or "DLSS SR output invalid")
            output[:, :, 3] = 1
            _session = (key, lib, handle, True)
            return output.astype(np.float32)
        except BaseException:
            shutdown()  # Never reuse temporal history from an interrupted frame.
            raise


atexit.register(shutdown)
