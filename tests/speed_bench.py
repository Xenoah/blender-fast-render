# SPDX-License-Identifier: GPL-3.0-or-later
"""Pelagos release-to-release test. Run in Blender. No scene rewrites."""
from pathlib import Path
import sys
import runpy
import bpy
import astra_ultra

idx=sys.argv.index('--')+1
out,mode,width,spp,count=sys.argv[idx:]
width,spp,count=int(width),int(spp),int(count)
assert mode in ('prior','fixed','guided','balanced','adaptive','cycles')
s=bpy.context.scene
version=tuple(astra_ultra.bl_info['version'])
assert version==((6,3,1) if mode=='prior' else (6,3,2))
if version==(6,3,2):
    s.astra.sampling={'guided':'GUIDED','balanced':'GUIDED','adaptive':'ADAPTIVE'}.get(mode,'FIXED')
    if mode=='balanced':
        s.astra.min_samples=8
        s.astra.noise=.16
    assert s.astra.reuse_bvh
    print("CPU OPTIONS",s.astra.sampling,s.astra.min_samples,s.astra.noise,flush=True)
sys.argv[idx:]=[out,mode,'CYCLES' if mode=='cycles' else 'CPU',str(width),str(spp),'--repeat',str(count)]
runpy.run_path(str(Path(__file__).with_name('heavy_render.py')),run_name='__main__')
