# SPDX-License-Identifier: GPL-3.0-or-later
"""History checks without NGX. Also exercises export when run with Blender.
python3 tests/test_temporal.py
blender -b --factory-startup --python-exit-code 1 -P tests/test_temporal.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from blender_fast_render import temporal


def test_history():
    temporal.clear()
    scene = SimpleNamespace(name='A',frame_current=1,camera=SimpleNamespace(name='Camera'))
    cam = np.array([0,0,2,0,-.5,-.5,-1,.1,.01,0,0,100,0,.01,0,0,0,0,0,0,0,0,-1,0],np.float32)
    tri = np.zeros((2,24),np.float32)
    data = dict(w=100,h=100,cam=cam,tri=tri,topology=b'first',view_layer='main')
    history,j1,flag,commit = temporal.prepare(scene,data)
    assert flag==1 and history.shape==(48,)
    assert np.allclose(j1,(0,-1/6)) and np.array_equal(history[24:],cam)
    assert commit() and not commit()
    cam[0] += .05
    tri[1,0] = 3
    scene.frame_current = 2
    history,j2,flag,unused = temporal.prepare(scene,data)
    assert flag==2 and history.flags.c_contiguous and history.dtype==np.float32
    assert np.allclose(j2,(-.25,1/6)) and history.shape==(66,)
    assert history[0]==cam[0] and history[24]==0 and np.all(history[48:]==0)
    scene.frame_current = 3  # No frame 2 commit.
    _,j,flag,commit = temporal.prepare(scene,data)
    assert flag==1 and j==j1 and not unused() and commit()
    scene.frame_current = 4
    assert temporal.prepare(scene,data)[0][57]==3
    for key,value in [('view_layer','other'),('topology',b'second'),('h',80),('w',200)]:
        assert temporal.prepare(scene,{**data,key:value})[2]==1
    moved = cam.copy()
    moved[0] += 100
    assert temporal.prepare(scene,{**data,'cam':moved})[2]==1
    for i in (3,7,8,11,12,20):
        changed = cam.copy()
        changed[i] += 1.
        assert temporal.prepare(scene,{**data,'cam':changed})[2]==1
    scene.camera.name = 'B'
    assert temporal.prepare(scene,data)[2]==1
    scene.camera.name = 'Camera'
    scene.name = 'Other'
    assert temporal.prepare(scene,data)[2]==1
    scene.name = 'A'
    scene.timeline_markers = [SimpleNamespace(frame=4,name='cut')]
    assert temporal.prepare(scene,data)[2]==1
    scene.timeline_markers = []
    scene.frame_current = 3
    assert temporal.prepare(scene,data)[2]==1
    scene.frame_current = 4
    _,_,flag,late = temporal.prepare(scene,data)
    assert flag==2
    temporal.clear()
    assert not late() and temporal.prepare(scene,data)[2]==1
    temporal.clear()
    print('PASS motion packing, Halton, cancellation, resets and late commits')


def test_blender():
    import bpy
    from blender_fast_render import export
    # Only the exporter runs. A registration-free source test needs no GPU SDK.
    if not hasattr(bpy.types.Scene,'astra'):
        bpy.types.Scene.astra = SimpleNamespace(device='CPU',samples=1,bounces=2,
                                                seed=42,threads=1,tile=16)
    scene = bpy.context.scene
    box = bpy.data.objects['Cube']

    def collect(frame):
        # Refresh the existing viewport graph after custom property changes.
        scene.update_tag()
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        data,_ = export.collect(graph,160,100)
        return graph.scene_eval,data

    scene.astra.device = 'CPU'
    assert 'topology' not in collect(1)[1]
    scene.astra.device = 'DLSS'
    ev,first = collect(1)
    assert first['view_layer']==bpy.context.view_layer.name
    assert temporal.prepare(ev,first)[3]()
    box.location.x += .2
    scene.camera.location.x += .05
    ev,second = collect(2)
    assert second['topology']==first['topology']
    packed,_,flag,done = temporal.prepare(ev,second)
    assert flag==2 and done()
    assert np.array_equal(packed[48:],first['tri'][:,:9].flatten())
    assert not np.array_equal(packed[48:],second['tri'][:,:9].flatten())
    box.scale.x = -1
    ev,mirror = collect(3)
    assert mirror['topology']!=second['topology'] and temporal.prepare(ev,mirror)[2]==1
    box.scale.x = 1
    box.name += ' copy'
    ev,renamed = collect(3)
    assert renamed['topology']!=second['topology'] and temporal.prepare(ev,renamed)[2]==1
    temporal.clear()
    print('PASS Blender evaluated transform continuity, winding and identity cuts')


if __name__=='__main__':
    test_history()
    if 'bpy' in sys.modules:
        test_blender()
