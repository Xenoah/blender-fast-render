# SPDX-License-Identifier: GPL-3.0-or-later
"""Astra OpenGL compute backend. No bpy calls, no imports of external GL packages."""
import ctypes as C
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager, ExitStack
from pathlib import Path
import sys
from threading import Event

import numpy as np

I, U, P, S, N = C.c_int32, C.c_uint32, C.c_void_p, C.c_char_p, C.c_ssize_t
Prototype = C.WINFUNCTYPE if sys.platform == "win32" else C.CFUNCTYPE


def _fn(lib, name, result, *args):
    proc = getattr(lib, name)
    proc.restype = result
    proc.argtypes = args
    return proc


@contextmanager
def _egl():
    egl = C.CDLL("libEGL.so.1")
    get = _fn(egl, "eglGetProcAddress", P, S)
    query = _fn(egl, "eglQueryString", S, P, I)
    exts = (query(None, 0x3055) or b"").split()
    platform = get(b"eglGetPlatformDisplayEXT")
    devices = get(b"eglQueryDevicesEXT")
    candidates = []
    if platform and b"EGL_EXT_platform_base" in exts:
        display = Prototype(P, U, P, P)(platform)
        if devices and b"EGL_EXT_platform_device" in exts and (
            b"EGL_EXT_device_enumeration" in exts or b"EGL_EXT_device_base" in exts
        ):
            ids, n = (P * 32)(), I()
            if Prototype(U, I, P, P)(devices)(32, ids, C.byref(n)):
                # Prefer a hardware device if Mesa also exposes a software device.
                info = get(b"eglQueryDeviceStringEXT")
                def software(device):
                    if not info or not (b"EGL_EXT_device_query" in exts or b"EGL_EXT_device_base" in exts):
                        return False
                    return b"EGL_MESA_device_software" in (Prototype(S, P, I)(info)(device, 0x3055) or b"")
                for device in sorted(ids[:n.value], key=software):
                    candidates.append(display(0x313F, device, None))
        if b"EGL_MESA_platform_surfaceless" in exts:
            candidates.append(display(0x31DD, None, None))
    candidates.append(_fn(egl, "eglGetDisplay", P, P)(None))

    init = _fn(egl, "eglInitialize", U, P, P, P)
    bind = _fn(egl, "eglBindAPI", U, U)
    choose = _fn(egl, "eglChooseConfig", U, P, P, P, I, P)
    create = _fn(egl, "eglCreateContext", P, P, P, P, P)
    pbuffer = _fn(egl, "eglCreatePbufferSurface", P, P, P, P)
    current = _fn(egl, "eglMakeCurrent", U, P, P, P, P)
    destroy = _fn(egl, "eglDestroyContext", U, P, P)
    free = _fn(egl, "eglDestroySurface", U, P, P)
    cfg = (I * 5)(0x3033, 1, 0x3040, 8, 0x3038)  # PBUFFER, OPENGL
    attrs = (I * 7)(0x3098, 4, 0x30FB, 3, 0x30FD, 1, 0x3038)  # 4.3 core
    size = (I * 5)(0x3057, 1, 0x3056, 1, 0x3038)
    for d in dict.fromkeys(candidates):
        if not d or not init(d, None, None) or not bind(0x30A2):
            continue
        config, num = P(), I()
        if not choose(d, cfg, C.byref(config), 1, C.byref(num)) or not num.value:
            continue
        ctx = create(d, config, None, attrs)
        if not ctx:
            continue
        with ExitStack() as cleanup:
            cleanup.callback(destroy, d, ctx)
            surface = pbuffer(d, config, size)
            if not surface:
                continue
            cleanup.callback(free, d, surface)
            if current(d, surface, surface, ctx):
                cleanup.callback(current, d, None, None, None)
                # EGLDisplay may be shared with the host. Never eglTerminate it.
                yield get
                return
    raise RuntimeError("EGL could not create an OpenGL 4.3 core pbuffer context")


@contextmanager
def _wgl():
    win, gdi, ogl = (C.WinDLL(x) for x in ("user32", "gdi32", "opengl32"))
    create = _fn(win, "CreateWindowExW", P, U, C.c_wchar_p, C.c_wchar_p,
                 U, I, I, I, I, P, P, P, P)
    current = _fn(ogl, "wglMakeCurrent", I, P, P)
    destroy = _fn(ogl, "wglDeleteContext", I, P)
    proc = _fn(ogl, "wglGetProcAddress", P, S)

    def get(name):
        address = proc(name)
        if address in (None, 1, 2, 3, P(-1).value):
            address = C.cast(getattr(ogl, name.decode(), None), P).value
        return address

    with ExitStack() as cleanup:
        hwnd = create(0, "STATIC", "", 0x80000000, 0, 0, 1, 1, None, None, None, None)
        if not hwnd:
            raise RuntimeError("Cannot create a hidden WGL window")
        cleanup.callback(_fn(win, "DestroyWindow", I, P), hwnd)
        dc = _fn(win, "GetDC", P, P)(hwnd)
        if not dc:
            raise RuntimeError("Cannot acquire a WGL device context")
        cleanup.callback(_fn(win, "ReleaseDC", I, P, P), hwnd, dc)
        # PIXELFORMATDESCRIPTOR (40 bytes), PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL
        pfd = (C.c_ubyte * 40)(40, 0, 1, 0, 0x24, 0, 0, 0, 0, 32)
        index = _fn(gdi, "ChoosePixelFormat", I, P, P)(dc, pfd)
        if not index or not _fn(gdi, "SetPixelFormat", I, P, I, P)(dc, index, pfd):
            raise RuntimeError("No WGL pixel format")
        old = _fn(ogl, "wglCreateContext", P, P)(dc)
        if not old:
            raise RuntimeError("Cannot initialize WGL")
        cleanup.callback(destroy, old)
        if not current(dc, old):
            raise RuntimeError("Cannot activate WGL")
        cleanup.callback(current, None, None)
        create_core = get(b"wglCreateContextAttribsARB")
        if not create_core:
            raise RuntimeError("Missing WGL_ARB_create_context")
        attrs = (I * 7)(0x2091, 4, 0x2092, 3, 0x9126, 1, 0)
        ctx = Prototype(P, P, P, P)(create_core)(dc, None, attrs)
        if not ctx:
            raise RuntimeError("WGL requires an OpenGL 4.3 driver")
        cleanup.callback(destroy, ctx)
        if not current(dc, ctx):
            raise RuntimeError("Cannot activate OpenGL 4.3 core context")
        cleanup.callback(current, None, None)
        yield get


class _GL:
    def __init__(self, get):
        self.get = get
        self.error = self.fn("GetError", U)
        name = self.fn("GetString", S, U)
        renderer = (name(0x1F01) or b"").decode(errors="replace")
        version = (name(0x1F02) or b"").decode(errors="replace").split()[0]
        software = any(x in renderer.lower() for x in (
            "llvmpipe", "softpipe", "swrast", "software", "swiftshader", "gdi generic", "basic render"))
        self.name = f"{'Software CPU | ' if software else ''}{renderer} | GL {version}"
        self.dispatch = self.fn("DispatchCompute", None, U, U, U)
        self.barrier = self.fn("MemoryBarrier", None, U)
        self.finish = self.fn("Finish", None)
        self.bind = self.fn("BindBuffer", None, U, U)
        self.base = self.fn("BindBufferBase", None, U, U, U)
        self.upload = self.fn("BufferData", None, U, N, P, U)
        self.read = self.fn("GetBufferSubData", None, U, N, N, P)
        self.batch = self.fn("Uniform4i", None, I, I, I, I, I)
        self.maximum = C.c_int64()
        self.fn("GetInteger64v", None, U, P)(0x90DE, C.byref(self.maximum))
        self.check("query")

    def fn(self, name, result, *args):
        address = self.get(("gl" + name).encode())
        if not address:
            raise RuntimeError("Missing gl" + name)
        return Prototype(result, *args)(address)

    def check(self, stage):
        error = self.error()
        if error:
            raise RuntimeError(f"OpenGL {stage}: error 0x{error:04x}")

    def compile(self):
        source = S(Path(__file__).with_name("pathtrace.comp").read_bytes())
        shader = self.fn("CreateShader", U, U)(0x91B9)
        self.fn("ShaderSource", None, U, I, P, P)(shader, 1, C.byref(source), None)
        self.fn("CompileShader", None, U)(shader)
        self._status("Shader", shader, 0x8B81)
        program = self.fn("CreateProgram", U)()
        self.fn("AttachShader", None, U, U)(program, shader)
        self.fn("LinkProgram", None, U)(program)
        self._status("Program", program, 0x8B82)
        self.fn("UseProgram", None, U)(program)
        self.check("compile")

    def _status(self, kind, obj, what):
        ok = I()
        self.fn("Get" + kind + "iv", None, U, U, P)(obj, what, C.byref(ok))
        if not ok.value:
            log = C.create_string_buffer(8192)
            self.fn("Get" + kind + "InfoLog", None, U, I, P, P)(obj, len(log), None, log)
            raise RuntimeError(f"GLSL {kind}: {log.value.decode(errors='replace')}")


def _context():
    if sys.platform == "win32":
        return _wgl()
    if sys.platform.startswith("linux"):
        return _egl()
    raise RuntimeError("OpenGL backend supports Windows and Linux only")


def _probe():
    with _context() as get:
        gl = _GL(get)
        gl.compile()
        return gl.name


def probe():
    """Always run GL on an isolated thread. Never swap out Blender's context."""
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            return True, pool.submit(_probe).result()
    except Exception as exc:
        return False, str(exc)


def _texture_data(data, mat, triangle_count):
    """Validate all addresses on the host before exposing them to the SSBOs."""
    from .cpu import _rows

    uv = data.get("uv")
    tex = data.get("tex")
    if not np.any(mat[:,10:12]):
        return np.empty((0,6), np.float32), np.empty((0,4), np.float32)
    if uv is None or tex is None:
        raise ValueError("Textured material requires UVs and texels")
    uv = _rows(uv, 6)
    tex = _rows(tex, 4)
    if len(uv) != triangle_count or len(tex) > 16777216:
        raise ValueError("Invalid UV count or texture buffer exceeds 16,777,216 texels")
    for m in mat:
        if m[10] == 0 and m[11] == 0:
            continue
        offset, width, height = int(m[0]), int(m[10]), int(m[11])
        if (offset != m[0] or width != m[10] or height != m[11]
                or min(width, height) < 1 or offset < 0 or offset + width*height > len(tex)):
            raise ValueError("Invalid texture address")
    return uv, tex


def _texture_buffers(tex, limit):
    # Two 128 MiB SSBOs can hold a 4096x4096 RGBA32F image without quantization.
    split = limit // 16
    return tex[:split], tex[split:]


def _geometry(tri, nmat, uv):
    from .cpu import gl_bvh

    if len(tri) and (np.any(tri[:, 18] < 0) or np.any(tri[:, 18] >= nmat)):
        raise ValueError("Invalid material index")
    nodes, order = gl_bvh(tri)
    # Rust emits preorder. Replace each branch's right index with the first
    # node after its subtree. The GPU can then skip any subtree without a
    # per-ray stack. Resolve runs of right children by pointer doubling.
    if len(nodes):
        tree = nodes.view(np.int32)
        branch = np.flatnonzero(tree[:,7] >= 0).astype(np.int32)
        links = np.empty(len(nodes), np.int32)
        links[0] = len(nodes)
        links[tree[branch,3]] = tree[branch,7]
        links[tree[branch,7]] = ~branch
        for _ in range(7):  # 2**6 > max depth
            missing = np.flatnonzero(links < 0)
            if not missing.size:
                break
            links[missing] = links[~links[missing]]
        else:
            raise RuntimeError("Unexpected BVH depth")
        tree[branch,7] = links[branch]
    # Reorder triangles to match leaves, and store edge vectors in place of v1/v2.
    packed = np.empty((len(tri), 20), np.float32)
    for start in range(0, len(tri), 65536):
        sl = slice(start, start+65536)
        v = tri[order[sl]]
        block = packed[sl]
        block[:, :3] = v[:, :3]
        block[:, 3] = v[:, 18]
        block[:, 4:7] = v[:, 3:6] - v[:, :3]
        block[:, 8:11] = v[:, 6:9] - v[:, :3]
        block[:, 7] = v[:, 9]
        block[:, 11:19] = v[:, 10:18]
        block[:, 19] = 0
    return nodes, packed, uv[order] if uv.size else uv


def _draw(gl, data, progress, cancel):
    from .cpu import _rows

    w, h = data["w"], data["h"]
    spp = data["samples"]
    depth = data["bounces"]
    if min(w, h, spp) < 1 or w*h > 268435456 or spp > 65536 or not 0 <= depth <= 32:
        raise ValueError("Invalid render dimensions or samples")
    cam = np.ascontiguousarray(data["cam"], dtype=np.float32)
    if cam.size != 24 or not np.isfinite(cam).all():
        raise ValueError("Invalid camera")
    mat = _rows(data["mat"], 12)
    lights = _rows(data["light"], 16)
    tri = _rows(data["tri"], 24)

    # A single SSBO cannot exceed GL_MAX_SHADER_STORAGE_BLOCK_SIZE.
    limit = gl.maximum.value
    def check(size):
        if size > limit:
            raise RuntimeError(f"Scene buffer needs {size} B, OpenGL limit {limit} B. Use CPU.")
    check(len(tri) * 80)
    uv, tex = _texture_data(data, mat, len(tri))
    first, second = _texture_buffers(tex, limit)
    check(second.nbytes)
    nodes, packed, uv = _geometry(tri, len(mat), uv)
    if cancel.is_set():
        raise InterruptedError
    gl.compile()
    side = 128
    chunk = min(8, max(1, 32//(1+depth)), max(1,24//max(1,len(lights))))
    out = np.empty((h, w, 4), np.float32)
    scratch = np.empty((side*side, 4), np.float32)
    buffers = (nodes, packed, mat, lights, scratch, uv, first, second)
    ids = (U * len(buffers))()
    gl.fn("GenBuffers", None, I, P)(len(ids), ids)
    ssbo = 0x90D2
    for index, arr in enumerate(buffers):
        check(arr.nbytes)
        gl.bind(ssbo, ids[index])
        # Leave room for one complete record even if this array is empty.
        size = arr.nbytes or arr.shape[1] * arr.itemsize
        gl.upload(ssbo, size, arr.ctypes.data if arr.size and index != 4 else None,
                  0x88E4 if index != 4 else 0x88E9)
        gl.base(ssbo, index, ids[index])
        gl.check("upload")
    # glGetBufferSubData reads the generic target, independent of indexed bindings.
    gl.bind(ssbo, ids[4])
    gl.batch(2, w, spp, len(lights), len(nodes))
    gl.fn("Uniform4fv", None, I, I, P)(3, 6, cam.ctypes.data)
    gl.check("uniforms")
    done = 0
    for y in range(0, h, side):
        th = min(side, h-y)
        for x in range(0, w, side):
            tw = min(side, w-x)
            gl.batch(0, x, y, tw, th)
            for offset in range(0, spp, chunk):
                if cancel.is_set():
                    raise InterruptedError
                count = min(chunk, spp-offset)
                gl.batch(1, offset, count, depth, data["seed"])
                gl.dispatch((tw+7)//8, (th+7)//8, 1)
                # Subsequent compute batches and final CPU readback must see SSBO writes.
                gl.barrier(0x2000 | 0x0200)
                if (offset//chunk) % 4 == 3:
                    gl.finish()
                gl.check("dispatch")
                done += count*tw*th
                progress[0] = done / (spp*w*h)
            gl.read(ssbo, 0, 16*tw*th, scratch.ctypes.data)
            gl.check("readback")
            out[y:y+th,x:x+tw] = scratch[:th*tw].reshape(th,tw,4)
    if not np.isfinite(out).all():
        raise RuntimeError("OpenGL produced non-finite radiance")
    if not cam.flat[15] and np.any(np.abs(out[:,:,3] - 1.0) > 1.e-5):
        raise RuntimeError("Incomplete OpenGL sample accumulation. Try CPU.")
    return out


def _worker(data, fraction, cancel):
    with _context() as get:
        gl = _GL(get)
        print("Astra OpenGL:", gl.name)
        return _draw(gl, data, fraction, cancel)


def render(data, progress):
    """Read only independent arrays on the worker. Join it even on cancellation."""
    fraction, cancel = [0.0], Event()
    if progress(0.0):
        raise InterruptedError
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(_worker, data, fraction, cancel)
        try:
            while not wait([task], timeout=0.08).done:
                if progress(fraction[0]):
                    raise InterruptedError
            result = task.result()
            if progress(1.0):
                raise InterruptedError
            return result
        finally:
            cancel.set()
