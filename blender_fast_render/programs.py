# SPDX-License-Identifier: GPL-3.0-or-later
"""Compile bounded, ray-dependent shader expressions for the Rust CPU path tracer.

Registers are numbered by instruction order. An eight-float descriptor per
material and one world descriptor precede shared instruction sequences.
"""
import math
import numpy as np

from .export import _surface, _resolve

_GEOMETRY={'Normal':1,'Incoming':2,'Position':3}
_MATH={'MULTIPLY':8,'ADD':9,'SUBTRACT':10,'MINIMUM':11,'MAXIMUM':12,'POWER':13,'DIVIDE':18}
_DYNAMIC={'NEW_GEOMETRY','LIGHT_PATH','CAMERA','TEX_CHECKER','GROUP'}


class _Graph:
    def __init__(self):
        self.lambert=True
        self.ops=[]
        self.memo={}
        self.budget=256
        self.object_colors=[]
        self.dynamic=False

    def op(self,code,a=0,b=0,c=0,xyz=(0.,0.,0.)):
        if len(self.ops)>=96:
            raise ValueError('Shader instruction limit')
        if 1<=code<=5 or code==15:
            self.dynamic=True
        index=len(self.ops)
        self.ops.append((code,a,b,c,*xyz,0.))
        return index

    def const(self,value):
        vec=tuple(float(x) for x in value[:3]) if hasattr(value,'__len__') else (float(value),)*3
        if len(vec)!=3 or not all(math.isfinite(x) and abs(x)<1.e30 for x in vec):
            raise ValueError('Invalid shader constant')
        return self.op(0,xyz=vec)

    def socket(self,socket,groups):
        self.budget-=1
        if self.budget<0:
            raise ValueError('Shader expression limit')
        out,stack=_resolve(socket,groups)
        if not out.is_output:
            return self.const(out.default_value)
        key=(out.as_pointer(),tuple(n.as_pointer() for n in stack))
        if key not in self.memo:
            self.memo[key]=self.node(out,stack)
        return self.memo[key]

    def node(self,out,stack):
        n=out.node
        kind=n.type
        def inp(index):
            return self.socket(n.inputs[index],stack)
        if kind in {'VALUE','RGB'}:
            return self.const(out.default_value)
        if kind=='NEW_GEOMETRY' and out.name in _GEOMETRY:
            return self.op(_GEOMETRY[out.name])
        if kind=='CAMERA' and out.name=='View Z Depth':
            return self.op(4)
        if kind=='LIGHT_PATH' and out.name=='Is Camera Ray':
            return self.op(5)
        if kind=='OBJECT_INFO' and out.name=='Color':
            reg=self.const(0.)
            self.object_colors.append(reg)
            return reg
        if kind=='VECT_MATH' and n.operation in {'DOT_PRODUCT','REFLECT'}:
            return self.op(6 if n.operation=='DOT_PRODUCT' else 7,inp(0),inp(1))
        if kind=='MATH':
            if n.operation=='ABSOLUTE':
                v=self.op(17,inp(0))
            else:
                v=self.op(_MATH[n.operation],inp(0),inp(1))
            return self.op(16,v) if n.use_clamp else v
        if kind=='TEX_CHECKER' and out.name=='Color' and not n.inputs['Scale'].is_linked:
            if not n.inputs['Vector'].is_linked:
                raise ValueError('Checker needs explicit coordinates')
            return self.op(15,inp('Vector'),inp(1),inp(2),xyz=(n.inputs['Scale'].default_value,0.,0.))
        if kind in {'MIX_RGB','MIX'} and out.type=='RGBA':
            if kind=='MIX' and n.data_type!='RGBA':
                raise ValueError('Mix node is not Color')
            f,a,b=(inp(0),inp(1),inp(2)) if kind=='MIX_RGB' else (inp(0),inp(6),inp(7))
            if kind=='MIX_RGB' or n.clamp_factor:
                f=self.op(16,f)
            if n.blend_type=='MIX':
                val=self.op(14,f,a,b)
            elif n.blend_type=='ADD':
                val=self.op(9,a,self.op(8,f,b))
            elif n.blend_type=='MULTIPLY':
                val=self.op(8,a,self.op(14,f,self.const(1.),b))
            elif n.blend_type=='SUBTRACT':
                val=self.op(10,a,self.op(8,f,b))
            else:
                raise ValueError('Unsupported shader blend')
            if (n.use_clamp if kind=='MIX_RGB' else n.clamp_result):
                return self.op(16,val)
            return val
        if kind=='VALTORGB' and out.name=='Color':
            ramp=n.color_ramp
            if ramp.color_mode!='RGB' or ramp.interpolation!='LINEAR':
                raise ValueError('Unsupported color ramp')
            x=inp('Fac')
            prev=ramp.elements[0]
            value=self.const(prev.color)
            for stop in list(ramp.elements)[1:]:
                span=stop.position-prev.position
                if span<=0:
                    raise ValueError('Repeated ramp position')
                t=self.op(10,x,self.const(prev.position))
                f=self.op(16,self.op(18,t,self.const(span)))
                value=self.op(14,f,value,self.const(stop.color))
                prev=stop
            return value
        raise ValueError(f'Unsupported shader node {kind}')

    def surface(self,socket,groups=(),depth=0):
        if depth>16:
            raise ValueError('Shader branch depth limit')
        out,stack=_resolve(socket,groups)
        if not out.is_output:
            raise ValueError('Unconnected shader')
        n=out.node
        def inp(i):
            return self.socket(n.inputs[i],stack)
        if n.type in {'BSDF_GLASS','BSDF_PRINCIPLED'}:
            self.lambert=False
        if n.type in {'BACKGROUND','EMISSION'}:
            return -1,self.op(8,inp('Color'),inp('Strength'))
        if n.type in {'BSDF_DIFFUSE','BSDF_GLASS'}:
            return inp('Color'),-1
        if n.type=='BSDF_PRINCIPLED':
            return inp('Base Color'),self.op(8,inp('Emission Color'),inp('Emission Strength'))
        if n.type in {'ADD_SHADER','MIX_SHADER'}:
            mix=n.type=='MIX_SHADER'
            f=self.op(16,inp(0)) if mix else None
            def combine(left,right):
                if left==right==-1:
                    return -1
                if not mix:
                    return self.op(9,left,right) if left>=0 and right>=0 else max(left,right)
                return self.op(14,f,left if left>=0 else self.const(0.),right if right>=0 else self.const(0.))
            a,b=(self.surface(n.inputs[int(mix)+i],stack,depth+1) for i in range(2))
            return tuple(combine(l,r) for l,r in zip(a,b))
        raise ValueError('Unsupported shader closure')


class Programs:
    def __init__(self,warnings,cpu):
        self.warnings=warnings
        self.cpu=cpu
        self.cache={}
        self.headers={}
        self.hide_diffuse=False
        self.sequences={}
        self.ops=[]

    def _compile(self,material,world):
        tree=getattr(material,'node_tree',None)
        if not tree or not any(n.type in _DYNAMIC for n in tree.nodes):
            return None
        surface=_surface(material,'OUTPUT_WORLD' if world else 'OUTPUT_MATERIAL')
        if not surface:
            return None
        graph=_Graph()
        try:
            base,emission=graph.surface(surface)
        except (ValueError,TypeError,OverflowError,KeyError,AttributeError):
            return None
        return (graph,base,emission) if graph.dynamic else None

    def add(self,index,material,obj=None,world=False):
        if not material:
            return False
        if world:
            self.hide_diffuse=not getattr(getattr(material,'cycles_visibility',None),'diffuse',True)
        if material not in self.cache:
            self.cache[material]=self._compile(material,world)
        compiled=self.cache[material]
        if not compiled:
            return False
        graph,base,emission=compiled
        if not self.cpu:
            self.warnings.add('Ray-dependent shader colors are approximate on GPU. Use CPU for per-ray evaluation')
        if graph.object_colors and obj is None:
            return False
        ops=graph.ops.copy()
        for i in graph.object_colors:
            ops[i]=(0,0,0,0,*obj.color[:3],0.)
        key=tuple(ops)
        if key not in self.sequences:
            if len(self.ops)+len(ops)>1048576:
                self.warnings.add('Shader expression table limit, using material estimates')
                return False
            self.sequences[key]=len(self.ops)
            self.ops.extend(ops)
        self.headers[index]=(self.sequences[key],len(ops),base,emission,float(graph.lambert))
        return True

    def pack(self,nm):
        if not self.ops:
            return np.empty((0,8),np.float32)
        if nm+1+len(self.ops)>4194304:
            self.warnings.add('Shader header limit, using material estimates')
            return np.empty((0,8),np.float32)
        result=np.zeros((nm+1+len(self.ops),8),np.float32)
        result[nm+1:]=self.ops
        for i,(start,count,base,emission,lambert) in self.headers.items():
            result[i,:5]=(nm+1+start,count,base,emission,lambert)
        result[nm,5]=float(self.hide_diffuse)
        return result
