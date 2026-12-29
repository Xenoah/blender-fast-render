# SPDX-License-Identifier: GPL-3.0-or-later
"""Run in Blender after installation with --addons blender_fast_render."""
import sys
from pathlib import Path
import numpy as np
import blender_fast_render
from blender_fast_render import cpu
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gl import scene

def run():
    assert blender_fast_render.bl_info['version']==(1,0,0)
    print('Testing',blender_fast_render.__file__)
    d=scene()
    d.update(reuse_bvh=True, samples=12)
    def frame(reused):
        progress=[]
        out=cpu.render(d,lambda f: progress.append(f) or False)
        assert d['stats']['reused'] is reused
        assert progress==sorted(progress) and progress[-1]==1.
        return out
    cpu.clear_cache()
    base=frame(False)
    assert np.array_equal(base,frame(True))
    d['cam'][0]+=.2
    moved=frame(True)
    assert not np.array_equal(moved,base)
    d['mat'][0,0]=.02
    tinted=frame(True)
    assert not np.array_equal(moved,tinted)
    d['tri'][-1,:9:3]+=.125
    adjusted=frame(False)
    assert not np.array_equal(tinted,adjusted)
    d['tri']=d['tri'][::-1].copy()
    frame(False)
    d.update(reuse_bvh=False)
    frame(False)
    d.update(reuse_bvh=True,sampling='ADAPTIVE',min_samples=4,noise=.24)
    d['cam'][15]=1
    plain=frame(False)
    assert d['stats']['mean_spp']<12
    d['sampling']='GUIDED'
    guided=frame(True)
    assert np.array_equal(guided[:,:,3],plain[:,:,3])
    assert not guided[guided[:,:,3]==0].any()
    d.update(threads=1,tile=7)
    assert np.array_equal(guided,frame(True))
    try:
        cpu.render(d,lambda progress: progress>=.95)
        raise AssertionError('should have cancelled')
    except InterruptedError:
        pass
    assert np.array_equal(guided,frame(True))
    cpu.clear_cache()
    assert np.array_equal(guided,frame(False))
    d=scene()
    d.update(reuse_bvh=True, samples=12, sampling='FIXED')
    d['mat'][:,9]=1.
    d['cam'][4:6]=-.8
    d['cam'][8]=1.6/d['w']
    d['cam'][13]=1.6/d['h']
    glass=frame(False)
    for mode in ['GUIDED','ADAPTIVE']:
        d.update(sampling=mode,min_samples=2,noise=1.)
        assert np.array_equal(glass,frame(True)) and d['stats']['mean_spp']==12.
    print('PASS glass full sampling, camera, materials, changed vertices/order, cache release, alpha, tile/worker independence, cancellation')
run()
