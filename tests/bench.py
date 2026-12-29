# SPDX-License-Identifier: GPL-3.0-or-later
"""Rebuild a studio still life and run a repeatable Blender render benchmark.

blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 \
    -P tests/bench.py -- --mode all --quality --out results
"""
import argparse
import json
import platform
import sys
import time
from math import cos, sin, pi
from pathlib import Path

import bpy
from mathutils import Vector

TAU = 2 * pi
FRONT = (pi/2, 0, 0)
UP = (0, 0, 0)
SEED = 42
THREADS = 4


def surface(name, color, metal=0.0, rough=0.38):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    node = mat.node_tree.nodes.get("Principled BSDF")
    mat.diffuse_color = (*color, 1.0)
    for key, value in [('Base Color', mat.diffuse_color), ('Metallic', metal),
                       ('Roughness', rough)]:
        node.inputs[key].default_value = value
    return mat


def link(name, data, pos, mat=None, rotation=UP):
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = pos
    obj.rotation_euler = rotation
    if mat:
        data.materials.append(mat)
    return obj


def mesh(name, pos, verts, faces, mat, rotation=UP):
    data = bpy.data.meshes.new(name)
    data.from_pydata(verts, [], faces)
    data.update()
    return link(name, data, pos, mat, rotation)


def bevel(obj, width, steps=4):
    if width > 0:
        mod = obj.modifiers.new('Edge radius', 'BEVEL')
        mod.width = width
        mod.segments = steps
        mod.harden_normals = True
        normal = obj.modifiers.new('Flat faces', 'WEIGHTED_NORMAL')
        normal.keep_sharp = True
    return obj


CORNERS = [(-1,-1,-1), (1,-1,-1), (1,1,-1), (-1,1,-1),
           (-1,-1,1), (1,-1,1), (1,1,1), (-1,1,1)]
SIDES = [(0,3,2,1), (4,5,6,7), (0,1,5,4), (1,2,6,5), (2,3,7,6), (3,0,4,7)]


def box(name, pos, size, mat, radius=0, rotation=UP):
    verts = [tuple(a*b*0.5 for a,b in zip(corner,size)) for corner in CORNERS]
    return bevel(mesh(name, pos, verts, SIDES, mat, rotation), radius)


def drum(name, pos, radius, depth, mat, edge=.008, rotation=FRONT, n=96, crown=0):
    """Cylinder with an optional shallow curved end cap."""
    rings = [(radius, -depth/2), (radius, depth/2)]
    if crown:
        rings += [(radius*(1-i/12), depth/2+crown*(1-(1-i/12)**2)) for i in range(1,12)]
    verts = [(r*cos(i*TAU/n), r*sin(i*TAU/n), z) for r,z in rings for i in range(n)]
    faces = [(i*n+j, i*n+(j+1)%n, (i+1)*n+(j+1)%n, (i+1)*n+j)
             for i in range(len(rings)-1) for j in range(n)]
    faces.extend((tuple(reversed(range(n))), tuple(range(len(verts)-n,len(verts)))))
    obj = mesh(name, pos, verts, faces, mat, rotation)
    for p in obj.data.polygons[:-2]:
        p.use_smooth = True
    return bevel(obj, edge, 2)


def marks(name, pos, radius, width, thickness, depth, count, mat,
          rotation=FRONT, step=1, start=0.0):
    verts, faces = [], []
    for i in range(0, count, step):
        a = i*TAU/count + start
        c, s = cos(a), sin(a)
        offset = len(verts)
        for x, y, z in CORNERS:
            r = radius+x*thickness/2
            t = y*width/2
            verts.append((r*c-t*s, r*s+t*c, z*depth/2))
        faces.extend(tuple(offset+j for j in f) for f in SIDES)
    return mesh(name, pos, verts, faces, mat, rotation)


def label(text, pos, size, mat, angle=0, spacing=1.08):
    data = bpy.data.curves.new('Type', 'FONT')
    data.body = text
    data.align_x, data.align_y = 'CENTER', 'CENTER'
    data.space_character = spacing
    data.size = size
    data.extrude = .0018
    data.resolution_u = 4
    obj = link(text, data, pos, mat, (pi/2, -angle, 0))
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.convert(target='MESH')
    obj.select_set(False)


def lens_profile(pos, bands, n=112):
    """Revolved shade with a recessed, opaque convex lens face."""
    verts, faces, mats = [], [], []
    for (r0, z0, _), (r1, z1, mat) in zip(bands,bands[1:]):
        offset = len(verts)
        verts.extend((r*cos(i*TAU/n), r*sin(i*TAU/n), z)
                     for r,z in ((r0,z0),(r1,z1)) for i in range(n))
        faces.extend((offset+i, offset+(i+1)%n, offset+n+(i+1)%n, offset+n+i)
                     for i in range(n))
        mats.append(mat)
    obj = mesh('Recess',pos,verts,faces,None,FRONT)
    for mat in mats:
        obj.data.materials.append(mat)
    for p in obj.data.polygons:
        p.material_index = p.index//n
        p.use_smooth = True


def meniscus(pos, color_bands, radius=.41, curve=.142, n=112):
    radii = [1-i/32 for i in range(32)]
    verts = [(radius*r*cos(i*TAU/n), radius*r*sin(i*TAU/n), curve*(1-r*r))
             for r in radii for i in range(n)]
    faces = [(i*n+j,i*n+(j+1)%n,(i+1)*n+(j+1)%n,(i+1)*n+j)
             for i in range(len(radii)-1) for j in range(n)]
    faces.append(tuple(range(len(verts)-n,len(verts))))
    obj = mesh('Convex coating',pos,verts,faces,None,FRONT)
    for _, mat in color_bands:
        obj.data.materials.append(mat)
    for p in obj.data.polygons:
        p.use_smooth = True
        p.material_index = next(k for k,(limit,_) in enumerate(color_bands)
                                if p.index//n < limit)


def camera_model():
    shell = surface('Lagoon enamel', (.021,.275,.256), .16,.31)
    leather = surface('Deep teal', (.012,.083,.078), .04,.49)
    steel = surface('Brushed nickel', (.57,.605,.60), .83,.28)
    titanium = surface('Titanium', (.19,.21,.23), .88,.26)
    gold = surface('Brass', (.85,.44,.13), .79,.25)
    coral = surface('Vermilion', (.92,.085,.023), .14,.28)
    black = surface('Anodized', (.022,.029,.039), .52,.31)
    gasket = surface('Rubber', (.009,.012,.019), .04,.49)
    ceramic = surface('Ivory', (.88,.784,.59), .10,.32)
    ink = surface('Ink', (.005,.009,.012), .02,.58)
    optical = surface('Indigo coating', (.014,.04,.104), .53,.18)
    aqua = surface('Blue coating', (.016,.18,.23), .55,.21)

    # Body and the split top plate
    box('Lower plate', (0,0,.105), (3.94,1.22,.21), steel, .085)
    box('Lower seal', (0,0,.207), (3.88,1.18,.052), black, .024)
    box('Body', (0,0,1.064), (3.96,1.226,1.72), shell, .15)
    box('Upper seal', (0,0,1.908), (3.87,1.17,.06), black,.026)
    box('Top plate', (0,0,2.134), (3.96,1.224,.438), ceramic,.094)
    box('Grip', (1.54,-.601,1.066), (.69,.228,1.57), leather,.098)
    for i in range(9):
        box('Grip ribs', (1.316+.055*i,-.715,1.066), (.018,.014,1.398),
            shell, .006)
    box('Switch slot', (-1.54,-.612,.62), (.34,.054,.52), leather,.026)
    for i in range(3):
        box('Meter', (-1.54,-.645,.499+.121*i), (.183,.031,.036),
            (coral,ceramic,ceramic)[i], .012)
    for r, y, m in [(.229,.63,black),(.196,.662,steel),(.145,.69,coral)]:
        drum('Self timer', (-1.489,-y,1.401), r,.049,m, n=48)
    box('Timer index',(-1.491,-.715,1.456),(.03,.01,.088),ceramic,.004)
    for side in (-1,1):
        box('Strap tab', (1.975*side,.076,1.735), (.138,.33,.206), steel,.05)
        drum('Strap stud', (2.05*side,.076,1.735), .076, .026, black,
             .005, (0,pi/2,0), 32)

    # Finder windows, mark, and accessory rail
    box('Finder bezel',(-1.314,-.614,2.134),(.94,.053,.343), titanium, .025)
    box('Finder',(-1.314,-.643,2.134),(.86,.024,.285),black,.011)
    for x,r,m in [(-1.562,.114,steel),(-1.562,.09,optical),
                  (-1.562,.056,aqua),(-1.093,.081,ink)]:
        drum('Finder optics',(x,-.67+.145*r,2.134),r,.016,m,.003,FRONT,32)
    label('A S T R A', (1.202,-.615,2.135), .252, black, spacing=1.0)
    box('Mark',(.588,-.615,2.135),(.088,.012,.139),coral,.004)
    box('Rail base',(-.16,.059,2.382),(.637,.651,.104), black,.034)
    for x in (-.427,.107):
        box('Rail', (x,.059,2.44),(.114,.631,.048),steel,.012)

    for x,r,count in [(-1.385,.366,48),(.701,.316,44),(1.48,.308,44)]:
        drum('Dial base',(x,0,2.379),r+.02,.085,black,.012,UP,64)
        drum('Dial wheel',(x,0,2.495),r,.172,steel,.018,UP,64)
        marks('Knurl',(x,0,2.494),r,.021,.017,.119,count,titanium,UP)
        drum('Dial crown',(x,0,2.579),r-.048,.024,black,.007,UP,64)
        if x<1.0:
            marks('Indices',(x,0,2.594),r-.096,.012,.061,.007,24,ceramic,UP)
            drum('Pin',(x,0,2.604),.064,.034,steel,.006,UP,32)
            box('Index',(x,-r+.092,2.60),(.025,.087,.009),coral,.003)
        else:
            drum('Shutter ring',(x,0,2.601),.213,.043,gold,.012,UP,64)
            drum('Shutter',(x,0,2.65),.176,.066,coral,.025,UP,64)

    # Lens, engraved scale and curved opaque coating
    x,z = -.025,1.062
    for r,y,d,m in [
            (.949,.615,.116,black),(.911,.702,.089,steel),
            (.889,.762,.045,gold),(.863,.849,.137,titanium),
            (.887,.937,.046,black),(.864,1.10,.27,gasket),
            (.888,1.262,.069,black),(.865,1.316,.036,steel),
            (.845,1.353,.049,black)]:
        drum('Objective',(x,-y,z),r,d,m,min(.009,d*.27),n=112)
    lens_profile((x,0,z),[
        (.84,1.345,None),(.845,1.368,black),(.845,1.525,black),
        (.833,1.545,titanium),(.829,1.562,steel),(.797,1.568,steel),
        (.788,1.57,black),(.588,1.57,black),(.566,1.565,titanium),
        (.554,1.544,black),(.554,1.513,gasket),(.538,1.51,gold),
        (.529,1.498,gold),(.529,1.467,gasket),(.49,1.46,black),
        (.486,1.442,titanium),(.466,1.44,gasket),(.448,1.422,black),
        (.446,1.40,gasket),(.40,1.393,black),(.398,1.365,gasket)])
    dark = surface('Aperture', (.002,.003,.007), .28,.085)
    blue = surface('Outer coating', (.011,.029,.066), .45,.115)
    meniscus((x,-1.389,z),[(4,blue),(5,optical),(8,blue),(9,aqua),
                          (11,optical),(13,blue),(14,optical),(32,dark)])
    marks('Focus knurl',(x,-1.103,z),.869,.025,.032,.229,128,black)
    marks('Aperture knurl',(x,-1.407,z),.846,.015,.018,.112,112,titanium)
    marks('Focus scale',(x,-.857,z),.863,.013,.008,.066,56,ceramic)
    box('Focus index',(x,-.86,z+.87),(.042,.119,.009),coral,.003)
    for word,hemi,step in [('A S T R A   6 . 3',1,.102),('1 : 1.8   /   5 0  m m',-1,.087)]:
        for i,s in enumerate(word):
            angle = (len(word)*.5-.5-i)*step
            if s!=' ':
                label(s,(x-.688*sin(angle),-1.574,z+hemi*.688*cos(angle)),.122,
                      ceramic,angle*hemi)
    for side in (-1,1):
        drum('Alignment',(x+side*.685,-1.575,z),.033,.016,coral,.005,FRONT,24)


def build_scene():
    scene = bpy.context.scene
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    camera_model()
    ground = surface('Warm stone',(.49,.409,.323),0,.64)
    box('Studio floor',(0,0,-.12),(250,250,.24),ground)
    scene.world = bpy.data.worlds.new('Sky fill')
    scene.world.use_nodes = True
    bg = scene.world.node_tree.nodes.get('Background')
    bg.inputs['Color'].default_value = (.69,.8,.96,1)
    bg.inputs['Strength'].default_value = .48
    target = Vector((0,-.22,1.19))
    camera = link('Product', bpy.data.cameras.new('Product'), (4.78,-11.84,5.65))
    camera.rotation_euler = (target-camera.location).to_track_quat('-Z','Y').to_euler()
    camera.data.lens = 78
    scene.camera = camera

    def area(name, pos, power, size, color):
        light = bpy.data.lights.new(name,'AREA')
        light.shape = 'RECTANGLE'
        light.size, light.size_y = size
        light.energy, light.color = power, color
        obj = link(name,light,pos)
        obj.rotation_euler = (target-obj.location).to_track_quat('-Z','Y').to_euler()

    area('Key',(-4.7,-4.65,6.9),710,(3.25,4.5),(1,.884,.732))
    area('Strip',(1.35,3.95,5.6),490,(3.4,1.1),(1,.818,.674))
    area('Softbox',(4.5,-4.5,3.48),280,(1.65,3.7),(.666,.84,1))

    area('Lens card',(-6.5,-7.5,2.1),125,(1.25,2.3),(.535,.818,1))
    scene.render.engine = 'CYCLES'
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1.0
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = THREADS
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'
    scene.render.dither_intensity = 0.0
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Medium High Contrast'
    scene.view_settings.exposure = 0
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 64
    scene.cycles.use_denoising = False
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.seed = SEED
    scene.cycles.pixel_filter_type = 'BOX'
    scene.cycles.filter_width = 1.0
    scene.cycles.blur_glossy = 0
    scene.cycles.max_bounces = 3
    scene.cycles.diffuse_bounces = scene.cycles.glossy_bounces = 3
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 800
    for screen in bpy.data.screens:
        for a in screen.areas:
            if a.type == 'VIEW_3D':
                a.spaces.active.region_3d.view_perspective = 'CAMERA'
                a.spaces.active.shading.color_type = 'MATERIAL'
                a.spaces.active.overlay.show_overlays = False
    return scene


def cpu_model():
    try:
        with open('/proc/cpuinfo',encoding='utf8') as cpuinfo:
            for line in cpuinfo:
                if line.startswith('model name'):
                    return line.partition(':')[2].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def write_images(scene, out, stem, linear):
    """Save the same Render Result twice, outside the timed region."""
    result = bpy.data.images['Render Result']
    settings = scene.render.image_settings
    png = out/f'{stem}.png'
    exr = out/f'{stem}.exr' if linear else None
    result.save_render(filepath=str(png),scene=scene)
    if exr:
        try:
            settings.file_format = 'OPEN_EXR'
            settings.color_depth = '32'
            settings.color_mode = 'RGB'
            settings.exr_codec = 'ZIP'
            result.save_render(filepath=str(exr),scene=scene)
        finally:
            settings.file_format = 'PNG'
            settings.color_mode = 'RGB'
            settings.color_depth = '8'
    for path in (png,exr):
        if path and (not path.exists() or path.stat().st_size < 64):
            raise RuntimeError(f'No image at {path}')
    return png.name, exr.name if exr else None


def run(args):
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    start = time.perf_counter()
    scene = build_scene()
    scene.cycles.max_bounces = scene.cycles.glossy_bounces = args.bounces
    scene.cycles.diffuse_bounces = args.bounces
    scene.render.threads = args.threads
    scene.render.filepath = '//astra-'
    build_seconds = time.perf_counter() - start
    if args.mode in ('demo', 'all'):
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(out/'astra_camera.blend'), compress=True,
                                    copy=True)
    if args.mode == 'demo':
        return
    width, height = args.width, args.height
    records = []

    def render(backend, samples, stem, phase='warm'):
        setup = time.perf_counter()
        seed = SEED+1000 if phase=='reference' else SEED
        if backend == 'CYCLES':
            scene.render.engine = 'CYCLES'
            scene.cycles.samples = samples
            scene.cycles.seed = seed
        else:
            scene.render.engine = 'ASTRA_ULTRA'
            if hasattr(scene.astra, 'incremental'):
                scene.astra.incremental = False  # always trace a complete benchmark frame
            scene.astra.threads = args.threads
            scene.astra.tile = args.tile
            scene.astra.seed = seed
            scene.astra.bounces = args.bounces
            scene.astra.fallback = False
            scene.astra.samples = samples
            scene.astra.device = backend
        scene.render.resolution_x = width
        scene.render.resolution_y = height
        start = time.perf_counter()
        status = bpy.ops.render.render()
        elapsed = time.perf_counter() - start
        if status != {'FINISHED'}:
            raise RuntimeError(f'{backend} render failed: {status!r}')
        png, exr = write_images(scene,out,stem,phase!='preview')
        row = dict(backend=backend, samples=samples, width=width, height=height,
                   phase=phase, seed=seed, warmup=phase=='cold', setup_seconds=start-setup,
                   seconds=elapsed, image=png, exr=exr)
        records.append(row)
        print('ASTRA_BENCH',json.dumps(row),flush=True)

    if args.mode in ('benchmark', 'all', 'repeat'):
        engines = ('CPU','CYCLES','GL') if args.mode == 'repeat' else ('CPU','CYCLES')
        stems = {'CPU':'astra', 'CYCLES':'cycles', 'GL':'gl'}
        for name in engines:
            render(name,args.samples,stems[name]+'_cold','cold')
        for rep in range(args.repeats):
            for name in (engines if rep % 2 == 0 else engines[::-1]):
                stem = stems[name]
                render(name,args.samples,stem if rep == 0 else f'{stem}_{rep+1}')
        if args.quality:
            # Interleave sample counts to distribute drift across settings.
            counts = [n for n in (2,4,8,16) if n != args.samples]
            for rep in range(args.repeats):
                for n in counts:
                    render('CPU',n,f'astra_{n}spp_{rep+1}','quality')
                counts = counts[1:]+counts[:1]
    if args.mode in ('reference','benchmark','all'):
        render('CYCLES', args.ref_samples, 'reference','reference')
    if args.mode in ('all','preview'):
        width,height = args.preview_width, args.preview_height
        render('CPU',args.preview_samples,'preview','preview')
    if args.mode in ('gl','cycles','astra'):
        render({'gl':'GL','cycles':'CYCLES','astra':'CPU'}[args.mode],
               args.samples,args.mode,'single')
    report = {
        'blender':bpy.app.version_string, 'platform':platform.platform(), 'cpu':cpu_model(),
        'threads':args.threads, 'tile':args.tile, 'seed':SEED,
        'scene_build_seconds':build_seconds, 'quality_sweep':args.quality,
        'max_bounces':args.bounces, 'filter':'BOX', 'denoise':False,
        'adaptive':False, 'transform':scene.view_settings.view_transform,
        'look':scene.view_settings.look, 'records':records
    }
    if args.mode=='astra':
        report['cpu_sampling']=getattr(scene.astra,'sampling','FIXED')
        report['adaptive']=report['cpu_sampling']!='FIXED'
        report['denoise']=report['cpu_sampling']=='GUIDED'
    name = 'timings' if args.mode in ('all','benchmark') else args.mode
    (out/f'{name}.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', default='all',
                        choices=['all','benchmark','repeat','demo','preview','cycles','reference','astra','gl'])
    parser.add_argument('--out', type=Path, default=Path('results'))
    parser.add_argument('--quality',action='store_true',
                        help='Also measure Astra at 2, 4, 8 and 16 spp in benchmark/all modes')
    for opt, default in [('width',384),('height',240),('samples',8),('bounces',3),
                         ('ref-samples',128),('repeats',3),('tile',16),('threads',THREADS),
                         ('preview-width',1280),('preview-height',800),('preview-samples',40)]:
        parser.add_argument('--'+opt, type=int, default=default)
    arguments = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    run(arguments)
