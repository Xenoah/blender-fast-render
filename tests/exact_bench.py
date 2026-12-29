# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender -b Pelagos.blend ... -- OUTPUT prior|new|detail|pearl 1920 32."""
from pathlib import Path
import sys
import json
import time
import runpy
import bpy

dest, mode, width, spp=sys.argv[sys.argv.index('--')+1:]
if mode=='prior':
    import astra_ultra as addon
else:
    import blender_fast_render as addon
assert addon.bl_info['version']==((6,3,2) if mode=='prior' else (6,3,3))
root=Path(dest)
root.mkdir(parents=True,exist_ok=True)
helper=runpy.run_path(str(Path(__file__).with_name('bench.py')))
s=bpy.context.scene
s.render.engine='ASTRA_ULTRA'
r,a=s.render,s.astra
assert len(s.objects)==738 and sum(o.type=='LIGHT' for o in s.objects)==5
assert not r.use_border and not r.film_transparent
r.resolution_percentage=100
r.resolution_x,r.resolution_y=int(width),int(width)*9//16
r.threads_mode='FIXED'
a.threads=r.threads=4
a.device='CPU'
a.samples=int(spp)
a.seed=42
a.tile=16
a.sampling='FIXED'
a.exact_shadows=a.fallback=False
a.reuse_bvh=True
a.bounces=6
info=dict(blender=bpy.app.version_string, addon=addon.bl_info['version'], threads=4,
    cpu=helper['cpu_model'](), size=[r.resolution_x,r.resolution_y],spp=a.samples,seed=a.seed,
    bounces=a.bounces, mode=a.sampling, tile=a.tile,rows=[])
print("LOADED",addon.__file__,flush=True)

def render(stem, incremental=False):
    if mode!='prior':
        a.incremental=incremental
    print("BEGIN", stem,flush=True)
    start=time.perf_counter()
    status=bpy.ops.render.render()
    seconds=time.perf_counter()-start
    assert status=={'FINISHED'}
    png,exr=helper['write_images'](s,root,stem,True)
    row=dict(stem=stem,seconds=seconds,incremental=incremental, png=png,exr=exr)
    info['rows'].append(row)
    (root/(mode+'.json')).write_text(json.dumps(info,indent=2)+'\n')
    print('RESULT',json.dumps(row),flush=True)

material=bpy.data.materials['Strata 0']
if mode in ('detail','pearl'):
    # Paint one small nickel moon or one pearl on the dial separately.
    name,x,y=('Satellite',-1.82,-2.78) if mode=='detail' else ('Minute pearl',4.858,0.)
    obj,=[o for o in s.objects if o.name.startswith(name) and
          abs(o.location.x-x)<1.e-4 and abs(o.location.y-y)<1.e-4]
    slot=obj.material_slots[0]
    material=slot.material.copy()
    slot.link='OBJECT'
    slot.material=material
    info['object']=obj.name

def paint(rgb):
    material.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value=(*rgb,1.)

if mode=='prior':
    render('prior')
else:
    render('cold',True)
    for n in range(3):
        render(f'still{n}',True)
    for n,c in enumerate([(.018,.308,.75),(.29,.016,.59),(.006,.53,.38)]):
        paint(c)
        render(f'paint{n}',True)
    render('oracle',False)
    if int(width)<=640:
        for n,c in enumerate([(.018,.308,.75),(.29,.016,.59)]):
            paint(c)
            render(f'oracle{n}',False)
