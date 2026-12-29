# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end color regression in Blender. Supply -- OUT [--baseline] [--gpu]."""
import math
from pathlib import Path
import sys

import bpy
import numpy as np

SIZE=256
RED=(.875,.03,.06)
GREEN=(.03,.75,.06)
BLUE=(.04,.06,.875)
GOLD=(.8,.45,.03)
WHITE=(1.,1.,1.)
TARGETS=[RED,GREEN,BLUE,GOLD, GREEN,RED,BLUE,WHITE, GOLD,BLUE,RED,GREEN, BLUE,RED,GOLD,WHITE]


def build():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    s=bpy.context.scene
    s.render.engine='ASTRA_ULTRA'
    s.render.resolution_percentage=100
    s.render.resolution_x=s.render.resolution_y=SIZE
    s.render.image_settings.file_format='OPEN_EXR'
    s.render.image_settings.color_depth='32'
    s.render.image_settings.color_mode='RGB'
    s.astra.fallback=False
    s.astra.bounces=0
    s.astra.samples=4
    s.astra.threads=2
    s.world.use_nodes=False
    s.world.color=(0,0,0)
    bpy.ops.object.camera_add(location=(0,0,3))
    s.camera=bpy.context.object
    s.camera.data.type='ORTHO'
    s.camera.data.ortho_scale=4
    bpy.ops.object.light_add(type='SUN',location=(0,0,2))
    bpy.context.object.data.energy=math.pi
    img=bpy.data.images.new('Green sample',width=2,height=2,float_buffer=True)
    img.pixels.foreach_set(np.tile(np.array((*GREEN,1.),np.float32),4))
    img.update()
    img.pack()
    for i,color in enumerate(TARGETS):
        bpy.ops.mesh.primitive_plane_add(size=1.,location=(i%4-1.5,i//4-1.5,0.))
        obj=bpy.context.object
        obj.name=f'Color {i}'
        obj.color=(*RED,1.)
        if i==6:
            obj.color=(*BLUE,1.)
            obj.data.materials.append(shared)
            continue
        m=bpy.data.materials.new(f'M {i}')
        obj.data.materials.append(m)
        m.diffuse_color=(*BLUE,1.)
        m.use_nodes=True
        t=m.node_tree
        new=t.nodes.new
        link=t.links.new
        shader=t.nodes.get('Principled BSDF')
        shader.inputs['IOR'].default_value=1.
        base=shader.inputs['Base Color']
        base.default_value=(*WHITE,1.)
        def rgb(c):
            n=new('ShaderNodeRGB')
            n.outputs[0].default_value=(*c,1.)
            return n.outputs[0]
        if i==0:
            link(rgb(color),base)
        elif i==1:
            n=new('NodeReroute')
            link(rgb(color),n.inputs[0])
            link(n.outputs[0],base)
        elif i in (2,3):
            n=new('ShaderNodeMix' if i==2 else 'ShaderNodeMixRGB')
            if i==2:
                n.data_type='RGBA'
            n.blend_type='MULTIPLY'
            f,a,b=[x for x in n.inputs if x.enabled]
            f.default_value=1.
            link(rgb(WHITE),a)
            link(rgb(color),b)
            link(next(o for o in n.outputs if o.enabled),base)
        elif i==4:
            tex=new('ShaderNodeTexImage')
            tex.image=img
            mapping=new('ShaderNodeMapping')
            mapping.inputs['Scale'].default_value=(1.5,1.5,1.)
            mapping.inputs['Rotation'].default_value=(0.,0.,.5)
            link(new('ShaderNodeTexCoord').outputs['UV'],mapping.inputs['Vector'])
            link(mapping.outputs['Vector'],tex.inputs['Vector'])
            mix=new('ShaderNodeMixRGB')
            mix.blend_type='MULTIPLY'
            mix.inputs[0].default_value=1.
            link(tex.outputs[0],mix.inputs[1])
            link(rgb(WHITE),mix.inputs[2])
            link(mix.outputs[0],base)
        elif i==5:
            shared=m
            link(new('ShaderNodeObjectInfo').outputs['Color'],base)
        elif i in (8,9,10):
            layer=obj.data.color_attributes.new(name='Tint',domain='POINT' if i==9 else 'CORNER',
                                                 type='BYTE_COLOR' if i==10 else 'FLOAT_COLOR')
            for datum in layer.data:
                datum.color=(*color,1.)
            if i==9:
                node=new('ShaderNodeAttribute')
                node.attribute_name=layer.name
            else:
                node=new('ShaderNodeVertexColor')
                node.layer_name=layer.name
            if i==10:
                obj.scale.x=-1
            link(node.outputs['Color'],base)
        elif i in (11,12):
            shader=new('ShaderNodeBsdfDiffuse' if i==11 else 'ShaderNodeEmission')
            link(rgb(color),shader.inputs['Color'])
            link(shader.outputs[0],t.nodes.get('Material Output').inputs[0])
        elif i==13:
            base.default_value=(*color,1.)
        elif i==14:
            n=new('ShaderNodeValToRGB')
            n.color_ramp.elements[0].color=(*color,1.)
            n.inputs[0].default_value=0.
            link(n.outputs['Color'],base)
        elif i==15:
            m.diffuse_color=(*WHITE,1.)
    return s


def frame(s,out,device,label):
    s.astra.device=device
    path=out/f'{device}-{label}.exr'
    s.render.filepath=str(path)
    assert bpy.ops.render.render(write_still=True)=={'FINISHED'}
    s.render.image_settings.file_format='PNG'
    s.render.image_settings.color_mode='RGB'
    s.render.image_settings.color_depth='8'
    bpy.data.images['Render Result'].save_render(filepath=str(path.with_suffix('.png')),scene=s)
    s.render.image_settings.file_format='OPEN_EXR'
    s.render.image_settings.color_depth='32'
    image=bpy.data.images.load(str(path),check_existing=False)
    try:
        arr=np.empty(SIZE*SIZE*4,np.float32)
        image.pixels.foreach_get(arr)
        pixels=arr.reshape(4,64,4,64,4)[:,16:48,:,16:48,:3].mean(axis=(1,3))
        return pixels.reshape(16,3)
    finally:
        bpy.data.images.remove(image)


def main():
    opts=sys.argv[sys.argv.index('--')+1:]
    out=Path(opts[0]).resolve()
    out.mkdir(exist_ok=True,parents=True)
    s=build()
    for device in (['CPU','GL','VULKAN'] if '--gpu' in opts else ['CPU']):
        rgb=frame(s,out,device,'materials')
        errors=np.max(abs(rgb-np.array(TARGETS)),axis=1)
        print(device,'RGB',np.round(rgb,4).tolist())
        print(device,'color target misses',int((errors>.008).sum()),'max error',float(errors.max()))
        if '--baseline' in opts:
            return
        assert np.max(errors)<.008,(device,rgb,errors)
    if hasattr(s.astra,'color_source'):
        bpy.data.objects['Color 0'].data.materials.clear()
        s.astra.color_source='OBJECT'
        obj=frame(s,out,'CPU','object')
        assert np.argmax(obj[0])==0 and np.argmax(obj[6])==2
        s.astra.color_source='VIEWPORT'
        viewport=frame(s,out,'CPU','viewport')
        assert np.argmax(viewport[1])==2 and np.ptp(viewport[15])<.01
    print('PASS linked colors, mixed images, shared Object Info, color attributes, explicit white')


if __name__=='__main__':
    main()
