# SPDX-License-Identifier: GPL-3.0-or-later
"""Run in Blender with the installed ZIP on Pelagos.blend. See heavy_run.sh."""
import argparse, hashlib, json, os, platform, runpy, sys, time
from pathlib import Path
import bpy
if 'astra_ultra' in bpy.context.preferences.addons and 'blender_fast_render' not in bpy.context.preferences.addons:
    import astra_ultra as blender_fast_render
    from astra_ultra import cpu
else:
    import blender_fast_render
    from blender_fast_render import cpu

helpers = runpy.run_path(str(Path(__file__).with_name('bench.py')))
p=argparse.ArgumentParser()
p.add_argument('out',type=Path)
p.add_argument('stem')
p.add_argument('backend',choices=['CPU','CYCLES','GL','VULKAN','RTX'])
p.add_argument('width',type=int)
p.add_argument('samples',type=int)
p.add_argument('--repeat',type=int,default=0)
p.add_argument('--all-lights',action='store_true')
p.add_argument('--seed',type=int,default=42)
args=p.parse_args(sys.argv[sys.argv.index('--')+1:])
assert cpu.library().astra_version() in (0x06030101,0x06030201,0x06030301,0x06030401,0x01000001)
s=bpy.context.scene
a,r,c=s.astra,s.render,s.cycles
assert s.camera.data.lens==50 and len(s.objects)==738
assert sum(o.type=='LIGHT' for o in s.objects)==5
out=args.out.resolve()
out.mkdir(exist_ok=True,parents=True)
r.engine='CYCLES' if args.backend=='CYCLES' else 'ASTRA_ULTRA'
r.resolution_x,r.resolution_y,r.resolution_percentage=args.width,args.width*9//16,100
assert r.resolution_x*9==r.resolution_y*16
r.threads_mode='FIXED'
a.threads=r.threads=4
if hasattr(a,'incremental'):
    a.incremental=False
a.tile=16
a.exact_shadows=args.all_lights
a.fallback=False
c.device='CPU'
a.device='CPU' if args.backend=='CYCLES' else args.backend
c.samples=a.samples=args.samples
c.seed=a.seed=args.seed
a.bounces=c.max_bounces=c.diffuse_bounces=c.glossy_bounces=c.transmission_bounces=6
assert not (c.use_adaptive_sampling or c.use_denoising or c.use_animated_seed or r.use_border or r.film_transparent)
assert c.pixel_filter_type=='BOX' and r.dither_intensity==0
info=dict(blender=bpy.app.version_string,addon=blender_fast_render.bl_info['version'],
          cpu=helpers['cpu_model'](),os=platform.platform(),width=r.resolution_x,height=r.resolution_y,
          threads=4,bounces=6,samples=a.samples,seed=a.seed,backend=args.backend,
          camera_mm=s.camera.data.lens,objects=len(s.objects),lights=5,all_lights=a.exact_shadows,
          transform=s.view_settings.view_transform,look=s.view_settings.look,
          denoise=c.use_denoising,adaptive=c.use_adaptive_sampling,filter=c.pixel_filter_type,
          cpu_sampling=getattr(a,'sampling','FIXED') if args.backend=='CPU' else None,
          minimum=getattr(a,'min_samples',None),noise_threshold=getattr(a,'noise',None),
          reuse_cpu_bvh=getattr(a,'reuse_bvh',False),
          measurements=[])
if args.backend=='CPU':
    info.update(adaptive=info['cpu_sampling']!='FIXED',denoise=info['cpu_sampling']=='GUIDED')
print('INSTALLED',blender_fast_render.__file__, flush=True)
for i in range(args.repeat+1):
    stem=args.stem+('' if not args.repeat else ('_cold' if i==0 else f'_{i}'))
    print('START',stem, args.backend, args.samples, 'spp',flush=True)
    start=time.perf_counter()
    status=bpy.ops.render.render()
    elapsed=time.perf_counter()-start
    if status!={'FINISHED'}:
        raise RuntimeError(f'No completed image {status!r}')
    png,exr=helpers['write_images'](s,out,stem,True)
    row=dict(stem=stem,seconds=elapsed,phase='cold' if not i else 'warm',
             save_seconds=time.perf_counter()-start-elapsed,png=png,exr=exr)
    info['measurements'].append(row)
    print('MEASURE',json.dumps(row),flush=True)
    (out/(args.stem+'.json')).write_text(json.dumps(info,indent=2)+'\n',encoding='utf8')
print('FINISHED',args.stem,flush=True)
