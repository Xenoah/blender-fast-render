# SPDX-License-Identifier: GPL-3.0-or-later
"""Three independent validation windows at FHD camera resolution.
Render this script in Blender with -- OUT, then run as python3 tests/heavy_regions.py OUT.
ROI extents are predetermined from the proof, not chosen from measurement errors.
"""
import json
import sys
from pathlib import Path
import numpy as np

W,H=1920,1080
# x,y from top left, then width and height.
ROIS={'globe':(587,255,208,192),'saturn':(1280,181,216,202),'glass':(1172,730,209,195)}


def create(root):
    import bpy
    import runpy
    import time
    write=runpy.run_path(str(Path(__file__).with_name('bench.py')))['write_images']
    folder=root/'regions'
    folder.mkdir(exist_ok=True,parents=True)
    s=bpy.context.scene
    r,c=s.render,s.cycles
    assert s.camera.data.lens==50 and len(s.objects)==738
    r.engine='CYCLES'
    r.resolution_x,r.resolution_y,r.resolution_percentage=W,H,100
    r.threads_mode,r.threads='FIXED',4
    c.samples,c.seed,c.device=128,1042,'CPU'
    c.max_bounces=c.diffuse_bounces=c.glossy_bounces=c.transmission_bounces=6
    assert not c.use_adaptive_sampling and not c.use_denoising and c.pixel_filter_type=='BOX'
    r.use_border=True
    r.use_crop_to_border=True
    details={}
    for name,(x,y,w,h) in ROIS.items():
        r.border_min_x,r.border_max_x=(x+.125)/W,(x+w+.125)/W
        r.border_min_y,r.border_max_y=(H-y-h+.125)/H,(H-y+.125)/H
        t=time.perf_counter()
        if bpy.ops.render.render()!={'FINISHED'}:
            raise RuntimeError('Reference region failed')
        details[name]={'seconds':time.perf_counter()-t,'box':[x,y,w,h]}
        png,exr=write(s,folder,name,True)
        test=bpy.data.images.load(str(folder/exr),check_existing=False)
        assert tuple(test.size)==(w,h), (name,list(test.size))
        bpy.data.images.remove(test)
    (folder/'times.json').write_text(json.dumps(details,indent=2)+'\n')


def analyze(root):
    from analyze import load_exr,compare
    from heavy_quality import inspect,frame_size
    from PIL import Image
    output={}
    for name in ['fhd_astra','fhd_cycles','uhd_astra']:
        path=root/'full'/(name+'.exr')
        if not path.exists():
            continue
        width,height=frame_size(path)
        assert (width,height)==((W,H) if name.startswith('fhd') else (W*2,H*2))
        with Image.open(path.with_suffix('.png')) as im:
            assert im.size==(width,height)
            im.verify()
        data=load_exr(path,(width,height))
        stats=inspect(data,name)
        output[name]=stats
        if width!=W:
            continue
        for case,(x,y,w,h) in ROIS.items():
            tgt=load_exr(root/'regions'/(case+'.exr'),(w,h))
            inspect(tgt,case)
            roi=data[y:y+h,x:x+w]
            vals=compare(roi,tgt)
            # Check orientation and integer border mapping against a subregion
            # with +/- two-pixel shifts. Do not correct any shift silently.
            distances={}
            for dy in range(-2,3):
                for dx in range(-2,3):
                    a=data[y+dy:y+dy+h,x+dx:x+dx+w]
                    distances[(dx,dy)]=float(np.mean(np.abs(a-tgt)))
            shift=min(distances,key=distances.get)
            vals['best_shift_mae']=shift
            assert shift==(0,0), (case,name,shift)
            stats[case]=vals
    (root/'full'/'quality.json').write_text(json.dumps(output,indent=2,allow_nan=False)+'\n')
    print(json.dumps(output,indent=2))


if __name__=='__main__':
    if '--' in sys.argv:
        create(Path(sys.argv[sys.argv.index('--')+1]).resolve())
    else:
        analyze(Path(sys.argv[1]).resolve())
