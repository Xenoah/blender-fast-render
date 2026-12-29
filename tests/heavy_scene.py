# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the original Pelagos astronomical instrument stress-test scene.
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/heavy_scene.py -- output.blend
"""
import sys, runpy, math, random
from pathlib import Path
import bpy, bmesh
import numpy as np
from mathutils import Vector
from math import sin,cos,pi,tau

helpers = runpy.run_path(str(Path(__file__).with_name('bench.py')))
surface, link, mesh, box, drum, marks, UP = (helpers[x] for x in ('surface','link','mesh','box','drum','marks','UP'))
cache = {}


def sphere(pos, r, mat, n=40, name='Rivet', rot=(0,0,0)):
    key = mat.name,n
    if key not in cache:
        m = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=n, v_segments=n//2, radius=1)
        bm.to_mesh(m)
        bm.free()
        m.materials.append(mat)
        m.polygons.foreach_set('use_smooth', np.ones(len(m.polygons), dtype=np.bool_))
        cache[key] = m
    obj = link(name, cache[key], pos, rotation=rot)
    obj.scale = (r,)*3
    return obj


def ring(pos, rad, wire, mat, rot=UP, n=224, k=12, name='Orbit'):
    key = mat.name, round(rad,6),round(wire,6),n,k
    if key not in cache:
        pts = [((rad+wire*cos(j*tau/k))*cos(i*tau/n),
                (rad+wire*cos(j*tau/k))*sin(i*tau/n),wire*sin(j*tau/k))
               for i in range(n) for j in range(k)]
        faces = [(i*k+j,(i+1)%n*k+j,(i+1)%n*k+(j+1)%k,i*k+(j+1)%k)
                 for i in range(n) for j in range(k)]
        o = mesh(name,pos,pts,faces,mat,rot)
        o.data.polygons.foreach_set('use_smooth', np.ones(len(faces),dtype=np.bool_))
        cache[key] = o.data
        return o
    return link(name,cache[key],pos,rotation=rot)


def enamel(obj, palette, style):
    m = obj.data
    for p in palette[1:]:
        m.materials.append(p)
    centers = np.empty(len(m.polygons)*3, np.float32)
    m.polygons.foreach_get('center',centers)
    x,y,z = centers.reshape(-1,3).T
    if style=='ocean':
        # Layered analytic relief on the globe. The fine islands are real facets.
        val = np.zeros_like(x)
        rng = np.random.default_rng(367)
        for f,w in [(5.,1.),(9.,.7),(16.,.46),(34.,.24),(65.,.15),(135.,.09)]:
            for _ in range(7):
                axis = rng.normal(size=3)
                a,b,c = axis*f/np.linalg.norm(axis)
                val += w*np.sin(x*a+y*b+z*c+rng.uniform(0,tau))
        ids = np.select([val>2.6, val>1.56,val>1.11,val>-.2], [4,3,2,1],default=0)
    else:
        wave = z+.010*np.sin(14*x+4*y+12*z)+.007*np.sin(31*x+12*z)
        val = .4*np.sin(wave*15)+.47*np.cos(wave*44)+.24*np.cos(wave*101)
        ids = np.select([val>.69,val>.27,val>-.16,val>-.57],[4,3,2,1],default=0)
    m.polygons.foreach_set('material_index',ids.astype(np.int32))
    m.update()


def build():
    s=bpy.context.scene
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    rng=random.Random(620)
    ink=surface('Midnight',(.005,.012,.029),.36,.28)
    field=surface('Star chart',(.008,.043,.082),.38,.38)
    satin=surface('Blue enamel',(.013,.055,.11),.52,.22)
    brass=surface('Machined brass',(.78,.356,.076),.87,.27)
    edge=surface('Pale gold',(.97,.662,.269),.81,.225)
    bronze=surface('Patinated bronze',(.33,.119,.038),.75,.36)
    nickel=surface('Nickel',(.55,.61,.68),.91,.21)
    ivory=surface('Porcelain',(.91,.777,.553),.21,.29)
    coral=surface('Cinnabar',(.72,.063,.015),.29,.248)
    turquoise=surface('Turquoise',(.012,.338,.348),.19,.265)
    blue=surface('Atlantic',(.008,.115,.179),.28,.207)
    green=surface('Reef',(.004,.195,.254),.34,.23)
    sand=surface('Warm land',(.839,.501,.146),.76,.25)
    frost=surface('Polar ice',(.963,.812,.468),.61,.23)
    amber=surface('Amber glass',(.99,.61,.199),0,.001)
    amber.node_tree.nodes['Principled BSDF'].inputs['Transmission Weight'].default_value=1.
    amber.node_tree.nodes['Principled BSDF'].inputs['IOR'].default_value=1.48
    star=surface('Inlay',(.91,.744,.483),.35,.32)
    sh=star.node_tree.nodes['Principled BSDF']
    sh.inputs['Emission Color'].default_value=(1,.765,.515,1)
    sh.inputs['Emission Strength'].default_value=.51
    box('Stage',(0,0,-.72),(90,90,.5),ink)
    for label,z,r,d,mat in [('Base',-.272,5.85,.37,bronze),('Case',-.094,5.774,.24,satin),
                            ('Bezel',.018,5.60,.074,brass),('Lacquer',.059,5.495,.055,ink),
                            ('Dial',.094,4.98,.038,field)]:
        drum(label,(0,0,z),r,d,mat,.013,UP,320)
    for r,t,z,m in [(5.794,.043,-.133,edge),(5.71,.099,-.014,brass),(5.55,.033,.059,edge),
                      (5.48,.014,.09,brass),(5.035,.025,.086,edge),(4.97,.013,.118,bronze),
                      (4.54,.021,.124,brass),(4.15,.008,.117,bronze),(3.19,.008,.117,bronze),
                      (2.47,.013,.119,brass),(1.42,.011,.118,edge)]:
        ring((0,0,z),r,t,m,n=320)
    marks('Scale',(0,0,.101),5.17,.017,.18,.022,360,brass,UP)
    marks('Divisions',(0,0,.121),5.21,.042,.32,.024,72,ivory,UP)
    marks('Vernier',(0,0,.122),4.68,.014,.116,.023,240,edge,UP)
    for i in range(120):
        a=tau*i/120
        sphere((4.858*cos(a),4.858*sin(a),.137),.063 if i%10==0 else .038,
               coral if i%10==0 else brass,40,'Minute pearl')
    for i in range(72):
        a=tau*(i+.5)/72
        sphere((5.37*cos(a),5.37*sin(a),.116),.049,edge,32)
    for i in range(330):
        a=rng.uniform(0,tau)
        r=math.sqrt(rng.uniform(.8,20.2))
        x,y=r*cos(a),r*sin(a)
        t=rng.uniform(.008,.024)
        sphere((x,y,.117),t,star if i%4 else brass,24,'Star')
        if i%11==0:
            for j in [0,1]:
                box('Starlight',(x,y,.123),(.011,.13,.013),star,rotation=(0,0,j*pi/2+.18))
    # Armillary rings and raised studs. All meshes are evaluated in the final render.
    for r,z,t,m in [(1.79,.34,.023,brass),(1.85,.34,.009,edge),(2.744,.306,.037,brass),
                     (2.819,.306,.013,edge),(3.66,.269,.022,edge),(3.744,.26,.012,brass),
                     (4.20,.23,.029,brass)]:
        ring((-.51,.1,z),r,t,m,n=320)
    for i in range(36):
        a=tau*i/36
        x,y=-.51+3.66*cos(a),.1+3.66*sin(a)
        drum('Mount',(x,y,.192),.079,.139,bronze,.004,UP,24)
        sphere((x,y,.279),.07,nickel,36)
    # Central, tilted globe with gold land and separate meridian hoops.
    origin=(-.89,.05,1.875)
    drum('Spindle',(origin[0],origin[1],.5),.25,.78,brass,.01,UP)
    for z,r in [(.186,.552),(.277,.424),(.374,.34)]:
        drum('Foot',(origin[0],origin[1],z),r,.118,edge,.02,UP)
    globe=sphere(origin,1.336,blue,400,'Pelagos',(.18,-.26,-.34))
    enamel(globe,[blue,green,turquoise,sand,frost],'ocean')
    axis=(.71,.36,-.32)
    for r,t,m in [(1.565,.044,brass),(1.625,.012,edge),(1.66,.009,edge)]:
        ring(origin,r,t,m,axis,384,16,'Ecliptic')
    ring(origin,1.49,.022,edge,(1.54,-.4,.84),384,16,'Meridian')
    # Latticed brass arm and moons.
    def satellite(x,y,z,r,mat,n):
        drum('Axis',(x,y,z*.5),r*.113,z,brass,.004,UP,32)
        drum('Bearing',(x,y,.192),r*.44,.154,bronze,.015,UP,48)
        ring((x,y,.269),r*.378,.019,edge,n=64,k=10)
        return sphere((x,y,z),r,mat,n,'Satellite',(.28,.24,-.17))
    c=(2.3,1.07,1.54)
    bands=[surface('Strata '+str(i),col,.24,.31) for i,col in enumerate([
        (.302,.071,.029),(.591,.209,.061),(.842,.39,.13),(.965,.639,.338),(.968,.826,.603)])]
    giant=satellite(*c,.782,bands[0],240)
    enamel(giant,bands,'gas')
    for j,(r,t,m) in enumerate([(1.02,.013,edge),(1.08,.031,brass),(1.145,.024,bronze),
                                 (1.19,.016,edge),(1.254,.025,brass),(1.31,.012,edge)]):
        ring(c,r,t,m,(-.42,.52,.2),224,12,'Saturn ring')
    for data in [(-3.0,-1.52,.751,.449,coral,144),(-3.55,1.68,.838,.345,ivory,120),
                 (1.53,-1.96,.849,.49,amber,160),(.562,-2.88,.504,.22,turquoise,96),
                 (3.248,-1.015,.57,.337,ivory,144),(.013,2.988,.621,.358,coral,120),
                 (-1.82,-2.78,.45,.166,nickel,96),(1.01,-.802,.668,.309,nickel,112)]:
        satellite(*data)
    s.world=bpy.data.worlds.new('Dusk')
    s.world.use_nodes=True
    bg=s.world.node_tree.nodes['Background']
    bg.inputs['Color'].default_value=(.238,.395,.618,1)
    bg.inputs['Strength'].default_value=.39
    aim=Vector((0,0,.86))
    def point(obj, at=aim):
        obj.rotation_euler=(at-obj.location).to_track_quat('-Z','Y').to_euler()
    s.camera=link('Pelagos',bpy.data.cameras.new('Pelagos'),(0,-10.35,10.48))
    s.camera.data.lens=50
    point(s.camera)
    for name,pos,pwr,w,h,col in [
        ('Sunset',(-4.1,-4.8,8.6),1190,4.2,4.2,(1,.821,.61)),
        ('Northern light',(3.28,4.81,6.1),875,3.8,1.3,(.38,.72,1)),
        ('Dawn',(5.72,-2.1,3.54),493,1.48,4.55,(1,.472,.229)),
        ('Strip',(-5,3.21,3.91),510,.9,3.58,(.78,.909,1)),
        ('Front',(0,-6.7,2.51),228,5.6,1.66,(.49,.695,1))]:
        l=bpy.data.lights.new(name,'AREA')
        l.shape='RECTANGLE'
        l.size,l.size_y,l.energy,l.color=w,h,pwr,col
        point(link(name,l,pos))
    r=s.render
    r.engine='CYCLES'
    r.resolution_x,r.resolution_y,r.resolution_percentage=1920,1080,100
    r.threads_mode,r.threads='FIXED',4
    r.image_settings.file_format='PNG'
    r.image_settings.color_mode='RGB'
    r.image_settings.color_depth='8'
    r.dither_intensity=0.
    r.film_transparent=False
    r.filepath='//pelagos-'
    s.view_settings.view_transform='AgX'
    s.view_settings.look='AgX - Medium High Contrast'
    c,a=s.cycles,s.astra
    a.device=c.device='CPU'
    a.threads,a.tile,a.fallback,a.exact_shadows=4,16,False,False
    c.use_denoising=c.use_adaptive_sampling=c.use_animated_seed=False
    c.pixel_filter_type,c.filter_width,c.blur_glossy='BOX',1.,0.
    a.samples=c.samples=32
    a.seed=c.seed=42
    a.bounces=c.max_bounces=c.diffuse_bounces=c.glossy_bounces=c.transmission_bounces=6
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=='VIEW_3D':
                v=area.spaces.active
                v.region_3d.view_perspective='CAMERA'
                v.shading.color_type='MATERIAL'
                v.overlay.show_overlays=False
    bpy.context.view_layer.update()
    instances=[o for o in bpy.context.evaluated_depsgraph_get().objects if o.type=='MESH']
    triangles=sum(len(o.data.loop_triangles) for o in instances)
    print('PE L A G O S', len(s.objects),len(instances),triangles,'triangles', flush=True)
    return s


if __name__=='__main__':
    path=Path(sys.argv[sys.argv.index('--')+1]).resolve()
    build()
    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(path),compress=True,copy=True)
