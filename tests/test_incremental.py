# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender -b --factory-startup --addons blender_fast_render -P tests/test_incremental.py"""
import sys
from pathlib import Path
from copy import deepcopy
import numpy as np
from blender_fast_render import cpu
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gl import scene


def test():
    d=scene()
    d.update(incremental=True,reuse_bvh=True,samples=5,bounces=4)
    cpu.clear_cache()
    def get():
        pixels=cpu.render(d,lambda f:False)
        return pixels,d['stats']['paths']
    total=d['w']*d['h']
    def check(a,step):
        assert a==step*total,(a,step,total)
    saved=[]
    def save(n):
        buf,rays=get()
        if n is not None:
            check(rays,n)
        saved.append((deepcopy(d),buf))
        return rays

    save(5)
    save(0)
    d['threads']=1
    save(0)
    d['samples']=17
    save(12)
    d['mat'][1,2]=.03
    rays=save(None)
    assert 0<rays<17*total
    assert np.count_nonzero(saved[-1][1]!=saved[-2][1])
    d['mat'][0,3]=.52
    d['samples']=21
    rays=save(None)
    assert 4*total<rays<=21*total
    d['samples']=7
    save(7)
    save(0)
    for key,index in [('cam',0),('cam',16),('tri',(0,9)),('light',(0,4)),('tri',(-1,0))]:
        d[key][index]+=.06
        save(7)
    d['tri'][0,18]=1
    save(7)
    d['seed']+=1
    save(7)
    d['bounces']=1
    save(7)
    d['exact_shadows']=True
    save(7)
    d['mat'][0,:3]=(0,0,0)
    d['mat'][0,10:]=(2,2)
    d['uv']=np.zeros((len(d['tri']),6),np.float32)
    d['tex']=np.full((4,4),.43,np.float32)
    save(7)
    save(0)
    d['tex'][2,1]=.9
    save(7)
    d['uv'][0,0]+=.1
    save(7)
    d['samples']=8
    try:
        cpu.render(d,lambda f:f>=.99)
        raise AssertionError("missed cancellation")
    except InterruptedError:
        pass
    save(8)
    cpu.clear_cache()
    save(8)
    for settings,reference in saved:
        settings.update(incremental=False,reuse_bvh=False,threads=3)
        actual=cpu.render(settings,lambda f:False)
        assert np.array_equal(reference.view('uint32'),actual.view('uint32')),np.abs(reference-actual).max()
    print('PASS',len(saved),'exact full recomputations including material edits, resume, UV, lights, changed camera and cancellation')


if __name__=='__main__':
    test()
