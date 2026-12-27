# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with Blender's --python or standalone Python + NumPy after building Rust."""
import sys
import time
import types
from pathlib import Path
import numpy as np

pkg = types.ModuleType("astra_gl_test")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "astra_ultra")]
sys.modules[pkg.__name__] = pkg
from astra_gl_test import cpu, gl


def triangle(v0, v1, v2, material=0):
    return [*v0, *v1, *v2, *([0,0,1]*3), material, 0,0,0,0,0]


def scene():
    tri = []
    # Grid forces internal BVH nodes; non-power-of-two image crosses tile boundaries.
    for i in range(16):
        x = (i-8)*0.125
        for j in range(16):
            y = (j-8)*0.125
            a, b = (x,y,0), (x+0.125,y,0)
            c, d = (x+0.125,y+0.125,0), (x,y+0.125,0)
            tri += [triangle(a,b,c), triangle(a,c,d)]
    tri += [triangle((-.75,-.75,.3),(.75,-.75,.3),(0,.75,.3),1)]
    w, h = 139, 131
    return dict(w=w,h=h,samples=9,bounces=1,seed=42,tile=16,threads=4,
                cam=np.array([0,0,1,1, -1.1,-1.1,0,.01, 2.2/w,0,0,100,
                              0,2.2/h,0,0, .125,.25,.5,0, 0,0,-1,0],np.float32),
                tri=np.array(tri,np.float32),
                mat=np.array([[.8,.3,.2,0,0,0,0,.5,1.5,0,0,0],
                              [.1,.3,.9,0,0,0,0,.5,1.5,0,0,0]],np.float32),
                light=np.array([[.8,0,.6,1,3,3,3,0,0,0,0,0,0,0,0,0]],np.float32))


def test_gl():
    ok, label = gl.probe()
    print(label)
    assert ok, label
    d = scene()
    times = []
    for i in range(3):
        before = time.perf_counter()
        out = gl.render(d,lambda _: False)
        times.append(time.perf_counter()-before)
        if i:
            assert np.array_equal(out, first)
        else:
            first = out
        print("Render", i+1, times[-1], "s", flush=True)
    assert out.shape == (d["h"],d["w"],4)
    assert out.dtype == np.float32 and np.isfinite(out).all()
    np.testing.assert_allclose(out[:,0],np.broadcast_to([.125,.25,.5,1],out[:,0].shape),atol=1e-6)
    assert np.all(out[:,:,3] == 1)
    assert out[65,69,2] > out[65,69,0]      # blue occluder
    assert out[65,28,0] < out[65,120,0]     # shadow
    assert out[25,50,2] > out[25,50,0]      # triangle broad base below
    assert out[105,50,2] < out[105,50,0]    # and narrow top above
    # 4 light transport variants, linear RGBA, paired CPU and GL streams.
    for metal, transmission in [(0,0), (1,0), (0,1), (0.25,0.45)]:
        area = scene()
        area["mat"][1,[3,9]] = (metal, transmission)
        area["light"][:] = [0,0,1.5,2,5,5,5,0,1,0,0,0,0,.65,0,0]
        area["bounces"] = 3
        gpu_image = gl.render(area, lambda _:False)
        cpu_image = cpu.render(area, lambda _:False)
        delta = np.abs(gpu_image-cpu_image)
        print("Metal",metal,"Transmission",transmission,
              "Mean absolute error",delta.mean(),"Peak",delta.max())
        # Different drivers can produce small rounding differences at ray boundaries.
        assert delta.mean() < 0.0005
    d["cam"][15] = 1
    d["cam"][3], d["cam"][6] = 0, -1
    d["samples"] = 1
    d["light"] = np.empty((0,16))
    d["bounces"] = 0
    d["mat"][1,4:7] = (1,2,3)
    image = gl.render(d,lambda _:False)
    np.testing.assert_allclose(image[65,69], [1,2,3,1])
    np.testing.assert_allclose(image[0,0], [0,0,0,0])
    d["tri"] = np.empty((0,24))
    assert not np.any(gl.render(d,lambda _:False))
    try:
        gl.render(scene(),lambda _:True)
    except InterruptedError:
        pass
    else:
        raise AssertionError("Cancellation ignored")
    print("OpenGL regression checks passed")


if __name__=="__main__":
    test_gl()
