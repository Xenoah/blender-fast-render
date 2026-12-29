# SPDX-License-Identifier: GPL-3.0-or-later
"""blender -b --factory-startup --addons blender_fast_render --python-exit-code 1 -P tests/texture.py -- [--gl]"""
import argparse
import math
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

from blender_fast_render import export

# Blender scanlines run from bottom to top. First row red and green, top blue and yellow.
COLORS = np.array([[1,0,0,1], [0,1,0,1], [0,0,1,1], [1,1,0,1]],np.float32)
SIZE = 64


def image(name, pixels):
    img = bpy.data.images.new(name,width=2,height=2,float_buffer=True)
    img.pixels.foreach_set(pixels.ravel())
    img.update()
    return img


def material(name, img):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    tree = mat.node_tree
    bsdf = tree.nodes.get('Principled BSDF')
    bsdf.inputs['IOR'].default_value = 1.0
    bsdf.inputs['Roughness'].default_value = 1.0
    tex = tree.nodes.new('ShaderNodeTexImage')
    tex.image = img
    tree.links.new(tex.outputs['Color'],bsdf.inputs['Base Color'])
    return mat,tex


def build():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    s = bpy.context.scene
    s.render.engine = 'ASTRA_ULTRA'
    s.render.resolution_percentage = 100
    s.render.resolution_x = s.render.resolution_y = SIZE
    s.render.image_settings.file_format = 'OPEN_EXR'
    s.render.image_settings.color_depth = '32'
    s.render.image_settings.color_mode = 'RGB'
    s.astra.fallback = False
    s.astra.bounces = 0
    s.astra.samples = 4
    s.astra.threads = 1
    bpy.ops.object.camera_add(location=(0,0,2))
    s.camera = bpy.context.object
    s.camera.data.type = 'ORTHO'
    s.camera.data.ortho_scale = 2
    bpy.ops.object.light_add(type='SUN',location=(0,0,1))
    bpy.context.object.data.energy = math.pi
    bpy.ops.mesh.primitive_plane_add(size=2)
    plane = bpy.context.object
    plane.scale.x = -1
    mesh = plane.data
    uv = mesh.uv_layers.new(name='RenderUV')
    uv.active_render = True
    mesh.uv_layers.active_index = 0
    for loop in mesh.loops:
        x,y,_ = mesh.vertices[loop.vertex_index].co
        # Deliberately outside [0,1] to test Repeat in both directions.
        uv.uv[loop.index].vector = (.5*x+1.5,.5*y-.5)
    blank = image('Spacer', np.ones((4,4),np.float32))
    img = image('Quadrants',COLORS)
    for name,source in [('Offset',blank),('Visible',img),('Duplicate',img)]:
        mat, tex = material(name,source)
        mesh.materials.append(mat)
        if name == 'Visible':
            tree = mat.node_tree
            node = tree.nodes.new('ShaderNodeUVMap')
            node.uv_map = uv.name
            tree.links.new(node.outputs['UV'],tex.inputs['Vector'])
    mesh.polygons[0].material_index = 1
    mesh.update()
    return s,plane


def check_export():
    graph = bpy.context.evaluated_depsgraph_get()
    data, warnings = export.collect(graph,SIZE,SIZE)
    assert not warnings, warnings
    assert data['uv'].shape == (2,6)
    assert data['tex'].shape == (8,4)
    assert np.allclose(data['tex'][4:],COLORS)
    indices = data['tri'][:,18].astype(int)
    assert np.all(data['mat'][indices][:,[0,10,11]] == [4,2,2])
    xyz = data['tri'][:,:9].reshape(-1,3)
    uv = data['uv'].reshape(-1,2)
    assert np.allclose(uv[:,0],1.5-.5*xyz[:,0])
    assert np.allclose(uv[:,1],.5*xyz[:,1]-.5)
    print('PASS texture atlas, active render layer and mirrored UV loops')


def frame(s,device,out):
    s.astra.device = device
    path = out/f'texture_{device}.exr'
    s.render.filepath = str(path)
    assert bpy.ops.render.render(write_still=True) == {'FINISHED'}
    img = bpy.data.images.load(str(path),check_existing=False)
    try:
        pixels = np.empty(SIZE*SIZE*4,np.float32)
        img.pixels.foreach_get(pixels)
        rgb = pixels.reshape(SIZE,SIZE,4)[:,:,:3]
        assert np.isfinite(rgb).all()
        # Plane has negative X scale. Samples are squares around texel centers.
        for i,(x,y) in enumerate(((16,16),(48,16),(16,48),(48,48))):
            sample = rgb[y-2:y+2,x-2:x+2].mean((0,1))
            target = COLORS[i^1,:3]
            assert np.max(abs(sample-target)) < .13, (device,i,sample,target)
        center = rgb[30:34,30:34].mean((0,1))
        assert np.max(abs(center-COLORS[:,:3].mean(0))) < .05, center
        print(f'PASS {device} mirrored quadrants, repeat and bilinear center',center)
    finally:
        bpy.data.images.remove(img)


def main(args,out):
    s,plane = build()
    check_export()
    if not args.export_only:
        frame(s,'CPU',out)
        if args.gl:
            frame(s,'GL',out)
    # An incompatible UV source must not leave a dangling texture descriptor.
    while plane.data.uv_layers:
        plane.data.uv_layers.remove(plane.data.uv_layers[0])
    plane.data.update()
    data,warnings = export.collect(bpy.context.evaluated_depsgraph_get(),SIZE,SIZE)
    assert warnings and data['tex'] is None and data['uv'] is None
    assert not data['mat'][:,10:].any()
    print('PASS missing UV fallback',warnings)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gl',action='store_true',help='Also test OpenGL, no CPU fallback')
    parser.add_argument('--export-only',action='store_true')
    parser.add_argument('--out',type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    if args.out:
        args.out.mkdir(exist_ok=True,parents=True)
        main(args,args.out.resolve())
    else:
        with tempfile.TemporaryDirectory() as tmp:
            main(args,Path(tmp))
