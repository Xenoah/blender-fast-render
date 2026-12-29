# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with Python + NumPy or Blender after building the Astra native library.

A Vulkan 1.2 ray-query driver is needed. Mesa lavapipe is sufficient. For
synchronization diagnostics, enable the Khronos validation layer externally.
"""
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from blender_fast_render import cpu, gl, vulkan
from test_gl import scene, triangle

# Both dimensions cross 64-pixel tiles. Width also crosses a 128-pixel tile.
W, H = 131, 67
LEFT, RIGHT, BOTTOM, TOP = 6.625, 126.625, 8.375, 60.375
PITCH = 1. / 16  # world units per input pixel on the z=0 panel
SKY = (.125, .0625, .03125)
PANEL = (.25, .5, .75)
Y, X = np.indices((H, W), dtype=np.float64) + .5  # bottom-up pixel centers


def fixture(ortho):
    def vertex(x, y):
        return (PITCH*(x-W/2), PITCH*(y-H/2), 0.)
    a, b = vertex(LEFT, BOTTOM), vertex(RIGHT, BOTTOM)
    c, d = vertex(RIGHT, TOP), vertex(LEFT, TOP)
    # Eye z=4, near=1, far=16. Perspective corner vectors are at unit depth.
    step = PITCH if ortho else PITCH / 4
    cam = [0,0,4,int(ortho), -W/2*step,-H/2*step,0 if ortho else -1,1,
           step,0,0,16, 0,step,0,0, *SKY,0, 0,0,-1,0]
    return dict(w=W,h=H,seed=42,threads=4,tile=16,bounces=0,samples=1,
                cam=np.array(cam, np.float32),
                mat=np.array([[0,0,0,0,*PANEL,.5,1,0,0,0]], np.float32),
                tri=np.array([triangle(a,b,c),triangle(a,c,d)], np.float32),
                light=np.empty((0,16),np.float32))


def panel_mask(x, y):
    return (x>LEFT) & (x<RIGHT) & (y>BOTTOM) & (y<TOP)


def check_frame(data, device, **kwargs):
    progress = []
    frame = vulkan.trace(data, progress.append, device, **kwargs)
    assert progress[0] == 0. and progress[-1] == 1.
    assert np.all(np.diff(progress) >= 0)
    assert frame.dtype == np.float32 and frame.shape == (data["h"],data["w"],8)
    assert np.isfinite(frame).all() and not frame[:,:,7].any()
    return frame


def check_projection(device):
    center_hits = panel_mask(X,Y)
    # Previous camera displacement and previous object displacement measured in
    # world-space pixel pitches. Expected screen-space deltas use top-left axes.
    cases = [
        (1, (0,0), (0,0), (0,0), (.25,.25)),
        (2, (0,0), (0,0), (0,0), (-.25,-.25)),
        (2, (-2,1), (0,0), (2,1), (0.,0.)),
        (2, (0,0), (-3,2), (-3,-2), (.25,-.25)),
        (2, (1,-1), (3,-4), (2,3), (-.25,.25)),
    ]
    for ortho in (False, True):
        data = fixture(ortho)
        # Conventional clip depth is (4-1)/(16-1) for an orthographic lens,
        # multiplied by far/z = 4 for perspective. A miss must have depth 1.
        expected_depth = np.where(center_hits, .2 if ortho else .8, 1.)
        peak_motion = peak_depth = 0.
        for mode, eye, obj, expected_mv, jitter in cases:
            previous = data["cam"].copy()
            previous[:2] += np.array(eye)*PITCH
            history = np.concatenate((data["cam"],previous))
            if mode == 2:
                vertices = data["tri"][:,:9].copy().reshape(-1,3)
                vertices[:,:2] += np.array(obj)*PITCH
                history = np.concatenate((history,vertices.ravel()))
            # 17 spp necessarily spans two dispatches. Every sample must use
            # the same jitter, and the second dispatch must retain depth/motion.
            data["samples"] = 17 if eye==(1,-1) else 1
            out = check_frame(data,device,history=history,jitter=jitter,mode=mode)
            color_hits = panel_mask(X+jitter[0],Y-jitter[1])
            if jitter == (.25,.25):
                assert np.any(color_hits != center_hits)
            expected_color = np.where(color_hits[:,:,None],PANEL,SKY)
            expected_motion = center_hits[:,:,None]*np.array(expected_mv)
            np.testing.assert_array_equal(out[:,:,:3], expected_color)
            np.testing.assert_array_equal(out[:,:,3], 1.)
            np.testing.assert_allclose(out[:,:,4],expected_depth,rtol=0,atol=2e-6)
            np.testing.assert_allclose(out[:,:,5:7],expected_motion,rtol=0,atol=1e-4)
            peak_depth = max(peak_depth, np.abs(out[:,:,4]-expected_depth).max())
            peak_motion = max(peak_motion, np.abs(out[:,:,5:7]-expected_motion).max())
        print("PASS", "orthographic" if ortho else "perspective",
              "5 cases, max depth error",peak_depth,"max motion error (px)",peak_motion,
              flush=True)


def check_parity(device, have_gl):
    def compare(d, label):
        out = check_frame(d,device)
        assert np.all(out[:,:,4] == 1) and not out[:,:,5:7].any()
        for name, backend in (("CPU",cpu), ("GL",gl)):
            if name=="GL" and not have_gl:
                continue
            ref = backend.render(d,lambda _:False)
            error = np.abs(out[:,:,:4]-ref)
            print(label, "VK vs", name, "MAE", error.mean(), "peak", error.max(), flush=True)
            # Drivers can differ at triangle edges and on rare long paths.
            assert error.mean() < 5e-4
            assert np.quantile(error, .99) < 2e-3

    for metal, transmission in [(0,0), (1,0), (0,1), (.25,.45)]:
        d = scene()
        d["mat"][1,[3,9]] = (metal,transmission)
        d["light"][:] = [0,0,1.5,2,5,5,5,0,1,0,0,0,0,.65,0,0]
        d["bounces"] = 3
        d["exact_shadows"] = True
        compare(d, f"Metal {metal}, transmission {transmission}")

    # A Lambert panel under a perpendicular pi-strength sun returns its
    # texture exactly. Index 0 is padding. The bottom-left texel is red.
    d = fixture(True)
    d.update(samples=9,
             mat=np.array([[1,0,0,0,0,0,0,.5,1,0,2,2]],np.float32),
             light=np.array([[0,0,1,1,np.pi,np.pi,np.pi,0,0,0,0,0,0,0,0,0]],np.float32),
             tex=np.array([[0,0,0,1], [1,0,0,0], [0,1,0,1],
                           [0,0,1,1], [1,1,1,1]],np.float32),
             uv=np.array([[-.25,-.25, 2.25,-.25, 2.25,2.25],
                          [-.25,-.25, 2.25,2.25, -.25,2.25]],np.float32))
    compare(d, "2x2 repeat texture")
    out = check_frame(d, device, mode=1, jitter=(.25,.25))
    u = (X+.25-LEFT)/(RIGHT-LEFT)*2.5-.25
    v = (Y-.25-BOTTOM)/(TOP-BOTTOM)*2.5-.25
    # With two texels per axis, wrapping bilinear interpolation forms a
    # triangle wave between the four center colors.
    green = 1.-np.abs((2*u-.5)%2-1)
    blue = 1.-np.abs((2*v-.5)%2-1)
    red = (1.-green)*(1.-blue)+green*blue
    reference = np.stack((red,green,blue),axis=-1)
    mask = panel_mask(X+.25,Y-.25)
    np.testing.assert_allclose(out[:,:,:3], np.where(mask[:,:,None],reference,SKY),
                               rtol=0,atol=4e-6)
    print("PASS bilinear repeat, UV interpolation, offset and jitter",flush=True)


def check_cancel_and_reuse(device):
    d = fixture(False)
    d["samples"] = 65536
    ticks = []
    def cancel_after_batch(fraction):
        ticks.append(fraction)
        return fraction > 0.
    try:
        vulkan.trace(d, cancel_after_batch, device)
    except InterruptedError:
        assert ticks[0]==0 and 0 < ticks[-1] < 1
    else:
        raise AssertionError("Expected a mid-render cancellation")
    print("PASS cancelled after completed work", ticks[-1], flush=True)
    # A fresh submission must still work. Check both background modes on a
    # model with no triangles and no lights.
    d.update(samples=2, tri=np.empty((0,24),np.float32))
    for transparent in (0,1):
        d["cam"][15] = transparent
        out = check_frame(d,device,mode=1)
        assert np.all(out[:,:,:4] == ((0.,0.,0.,0.) if transparent else (*SKY,1.)))
        assert np.all(out[:,:,4:] == (1.,0.,0.,0.))
    print("PASS device reuse after cancellation, empty scene and transparency",flush=True)


def test_vk():
    device = vulkan.info()
    print(vulkan.label(device), flush=True)
    have_gl, message = gl.probe()
    print("OpenGL reference" if have_gl else "Skipping OpenGL reference",message,flush=True)
    check_projection(device)
    check_parity(device,have_gl)
    check_cancel_and_reuse(device)
    print("PASS Vulkan ray query regressions",flush=True)


if __name__ == "__main__":
    test_vk()
