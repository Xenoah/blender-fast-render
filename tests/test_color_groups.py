# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender CLI regression for nested groups, shader branches and true neutrals."""
from pathlib import Path
import sys
import runpy
import bpy
import numpy as np

fixture=runpy.run_path(str(Path(__file__).with_name('test_color.py')))
R,G,B,Y,W=[fixture[c] for c in ('RED','GREEN','BLUE','GOLD','WHITE')]


def interface(tree, direction, kind):
    return tree.interface.new_socket(name='色指定' if direction=='INPUT' else '出力',
                                     in_out=direction,socket_type='NodeSocket'+kind)


def make_group(name,kind,inner=None):
    t=bpy.data.node_groups.new(name,'ShaderNodeTree')
    interface(t,'INPUT','Color')
    interface(t,'OUTPUT',kind)
    src=t.nodes.new('NodeGroupInput')
    dst=t.nodes.new('NodeGroupOutput')
    if inner:
        n=t.nodes.new('ShaderNodeGroup')
        n.node_tree=inner
        t.links.new(src.outputs[0],n.inputs[0])
        wire=n.outputs[0]
    elif kind=='Shader':
        n=t.nodes.new('ShaderNodeBsdfDiffuse')
        t.links.new(src.outputs[0],n.inputs['Color'])
        wire=n.outputs[0]
    else:
        wire=src.outputs[0]
    t.links.new(wire,dst.inputs[0])
    return t


def setup():
    s=fixture['build']()
    s.world.use_nodes=True
    bg=next(n for n in s.world.node_tree.nodes if n.type=='BACKGROUND')
    bg.inputs['Strength'].default_value=0.
    single=make_group('Textile','Shader')
    nested=make_group('Nested','Shader',single)
    tint=make_group('Tint','Color')
    colors=[R,G,B,Y, R,G,B,W, R,G,B,Y, R,G,B,W]
    for i,c in enumerate(colors):
        obj=bpy.data.objects[f'Color {i}']
        mat=bpy.data.materials.new(f'Grouped {i}')
        obj.data.materials[0]=mat
        mat.diffuse_color=(*W,1.)
        mat.use_nodes=True
        tree=mat.node_tree
        tree.nodes.clear()
        new,wire=tree.nodes.new,tree.links.new
        out=new('ShaderNodeOutputMaterial')
        def rgb():
            n=new('ShaderNodeRGB')
            n.outputs[0].default_value=(*c,1.)
            return n.outputs[0]
        def bsdf(color):
            n=new('ShaderNodeBsdfDiffuse')
            n.inputs[0].default_value=(*color,1.)
            return n
        def group(t):
            n=new('ShaderNodeGroup')
            n.node_tree=t
            return n
        if i<=3:
            surface=group(single if i<2 else nested)
            if i%2:
                wire(rgb(),surface.inputs[0])
            else:
                surface.inputs[0].default_value=(*c,1.)
        elif i<=7:
            surface=bsdf(W)
            n=group(tint)
            if i==4:
                t=group(tint)
                wire(rgb(),t.inputs[0])
                wire(t.outputs[0],n.inputs[0])
            elif i==5:
                tex=new('ShaderNodeTexImage')
                tex.image=bpy.data.images['Green sample']
                wire(tex.outputs['Color'],n.inputs[0])
            elif i==6:
                obj.color=(*c,1.)
                wire(new('ShaderNodeObjectInfo').outputs['Color'],n.inputs[0])
            else:
                n.inputs[0].default_value=(*c,1.)
                mat.diffuse_color=(*B,1.)
            wire(n.outputs[0],surface.inputs['Color'])
        elif i<=10:
            surface=new('ShaderNodeMixShader')
            f=[0.,1.,.25][i-8]
            surface.inputs[0].default_value=f
            wire(bsdf(c if i!=9 else W).outputs[0],surface.inputs[1])
            wire(bsdf(c if i==9 else W).outputs[0],surface.inputs[2])
            if i==10:
                colors[i]=tuple(.75*v+.25 for v in c)
        elif i==11:
            surface=new('ShaderNodeAddShader')
            n=new('ShaderNodeEmission')
            n.inputs['Color'].default_value=(*c,1.)
            wire(bsdf((0.,0.,0.)).outputs[0],surface.inputs[0])
            wire(n.outputs[0],surface.inputs[1])
        elif i==12:
            surface=bsdf(W)
            n=group(tint)
            n.inputs[0].default_value=(*c,1.)
            m=new('ShaderNodeMixRGB')
            m.inputs[0].default_value=.5
            wire(n.outputs[0],m.inputs[1])
            m.inputs[2].default_value=(*c,1.)
            wire(m.outputs[0],surface.inputs[0])
        elif i==13:
            surface=new('ShaderNodeEmission')
            n=group(tint)
            n.inputs[0].default_value=(*c,1.)
            wire(n.outputs[0],surface.inputs['Color'])
        elif i==14:
            surface=new('ShaderNodeBsdfPrincipled')
            surface.inputs['IOR'].default_value=1.
            n=group(tint)
            n.inputs[0].default_value=(*c,1.)
            wire(n.outputs[0],surface.inputs['Base Color'])
        else:
            surface=bsdf(W)
            mat.diffuse_color=(*R,1.)
        wire(surface.outputs[0],out.inputs['Surface'])
    return s,np.array(colors)


if __name__=='__main__':
    opts=sys.argv[sys.argv.index('--')+1:]
    folder=Path(opts[0]).resolve()
    folder.mkdir(exist_ok=True,parents=True)
    s,expected=setup()
    for device in (['CPU','GL','VULKAN'] if '--gpu' in opts else ['CPU']):
        actual=fixture['frame'](s,folder,device,'groups')
        errors=np.max(abs(actual-expected),axis=1)
        print(device,'group target misses',int((errors>.008).sum()),'max error',float(errors.max()))
        if '--baseline' not in opts:
            assert errors.max()<.008,(actual,expected)
            print('PASS',device,'nested shader/color groups, interface defaults, links, branches, emission and explicit white')
