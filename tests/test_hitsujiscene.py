# SPDX-License-Identifier: GPL-3.0-or-later
"""Open the user's Hitsuji scene with --disable-autoexec before running this test."""
import bpy
import statistics
import sys
import time
import json
from pathlib import Path
import numpy as np

out,mode=sys.argv[sys.argv.index('--')+1:]
out=Path(out)
out.mkdir(exist_ok=True,parents=True)
scene=bpy.context.scene
scene.frame_set(174)
r=scene.render
assert r.resolution_x==960 and r.resolution_y==720
r.resolution_percentage=100
r.threads_mode='FIXED'
r.threads=4
if hasattr(r.image_settings,'media_type'):
    r.image_settings.media_type='IMAGE'
r.image_settings.file_format='PNG'
r.image_settings.color_mode='RGB'
r.image_settings.color_depth='8'
assert mode in ('old','new','cycles','reference','installed')
spp = 64 if mode=='reference' else 16
cycles = mode in ('cycles','reference')
if cycles:
    r.engine='CYCLES'
    scene.cycles.device='CPU'
    scene.cycles.samples=spp
    scene.cycles.max_bounces=3
    scene.cycles.use_adaptive_sampling=False
    scene.cycles.use_denoising=False
else:
    import blender_fast_render as plugin
    print(plugin.__file__,plugin.bl_info['version'])
    r.engine='ASTRA_ULTRA'
    a=scene.astra
    a.threads=4
    a.device='CPU'
    a.samples=16
    a.bounces=3
    a.color_source='MATERIAL'
    a.sampling='FIXED'
    a.fallback=False
    a.seed=42
    # Force all samples for the timed repetitions. Geometry can stay cached.
    a.incremental=mode=='installed'
t=time.perf_counter()
assert bpy.ops.render.render()=={'FINISHED'}
sec=time.perf_counter()-t
image=bpy.data.images['Render Result']
image.save_render(filepath=str(out/(mode+'.png')),scene=scene)
r.image_settings.file_format='OPEN_EXR'
r.image_settings.color_depth='32'
image.save_render(filepath=str(out/(mode+'.exr')),scene=scene)
im=bpy.data.images.load(str(out/(mode+'.exr')),check_existing=False)
w,h=im.size
arr=np.empty(w*h*4,np.float32)
im.pixels.foreach_get(arr)
rgb=arr.reshape(-1,4)[:,:3]
assert np.isfinite(rgb).all() and np.ptp(rgb)>.03
metrics=dict(blender=bpy.app.version_string,version=list(plugin.bl_info['version']) if not cycles else None,
             mode=mode,seconds=sec,width=w,height=h,frame=scene.frame_current,spp=spp,bounces=3,
             colorful_pct=float((np.ptp(np.clip(rgb,0,1),axis=1)>.08).mean()*100),
             clipped_white_pct=float((rgb.min(axis=1)>=1).mean()*100),mean_rgb=rgb.mean(axis=0,dtype=np.float64).tolist())
if mode in ('new','cycles'):
    times = []
    for _ in range(3):
        t=time.perf_counter()
        assert bpy.ops.render.render()=={'FINISHED'}
        times.append(time.perf_counter()-t)
    metrics.update(warm_full_seconds=times, warm_full_median=statistics.median(times))
    assert metrics['colorful_pct'] > 75 and metrics['clipped_white_pct'] < 3, metrics
print('RESULT',metrics)
(out/(mode+'.json')).write_text(json.dumps(metrics,indent=2)+'\n')
