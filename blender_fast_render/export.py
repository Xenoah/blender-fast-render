# SPDX-License-Identifier: GPL-3.0-or-later
"""Flatten the evaluated Blender dependency graph into the Rust/GL wire layout."""
import math
from mathutils import Euler, Vector
import numpy as np


def _shader(datablock, output):
    if not datablock or not datablock.use_nodes or not datablock.node_tree:
        return None
    tree = datablock.node_tree
    active = next((n for n in tree.nodes if n.type == output and n.is_active_output), None)
    if active and active.inputs['Surface'].is_linked:
        try:
            socket=_source(active.inputs['Surface'])
            return socket.node if socket else None
        except ValueError:
            return None
    return None


class _Textures:
    """Deduplicated, bottom-up RGBA atlas. Texel offsets are exact float32 integers."""
    def __init__(self):
        self.cache = {}
        self.parts = []
        self.stored = {}
        self.count = 0

    def read(self, image):
        if image in self.cache:
            return self.cache[image]
        if image is None or image.source not in {'FILE', 'GENERATED'}:
            raise ValueError('Requires a single loaded image or generated texture')
        w,h = image.size
        n = w*h
        if not n or len(image.pixels) != 4*n:
            raise ValueError(f'Cannot read RGBA pixels for {image.name}')
        if self.count+n > 16777216:
            raise ValueError('Scene exceeds the 16,777,216 texel limit')
        space = image.colorspace_settings.name
        if not image.is_float and space not in ('sRGB','Non-Color','Raw','Linear','Linear Rec.709'):
            raise ValueError(f'Unsupported byte image color space {space}')
        pixels = np.empty(n*4, np.float32)
        image.pixels.foreach_get(pixels)
        rgba = pixels.reshape(n,4)
        if not np.isfinite(rgba).all():
            raise ValueError(f'Invalid pixels in {image.name}')
        # Blender exposes byte-backed pixels normalized but still encoded.
        # Float buffers (including EXR) are already scene-linear or raw data.
        if not image.is_float and space == 'sRGB':
            for i in range(0,n,262144):
                rgb = rgba[i:i+262144,:3]
                rgb[:] = np.where(rgb <= .04045, rgb/12.92, ((rgb+.055)/1.055)**2.4)
        self.cache[image] = (rgba,w,h)
        return self.cache[image]

    def add(self,key,rgba,w,h):
        if key is not None and key in self.stored:
            return self.stored[key]
        n=w*h
        if self.count+n>16777216:
            raise ValueError('Scene exceeds the 16,777,216 texel limit')
        if not np.isfinite(rgba).all():
            raise ValueError('Invalid color data')
        descriptor = (self.count,w,h)
        if key is not None:
            self.stored[key]=descriptor
        self.parts.append(rgba)
        self.count += n
        return descriptor

    def packed(self):
        if not self.parts:
            return None
        return self.parts[0] if len(self.parts)==1 else np.concatenate(self.parts)


def _base_map(node,context):
    if not context.uv_name:
        raise ValueError('Missing render UV map')
    if node.projection != 'FLAT' or node.extension != 'REPEAT':
        raise ValueError('Image textures require Flat projection and Repeat extension')
    if node.interpolation != 'Linear':
        context.warnings.add('Image textures use bilinear filtering')
    uv_name=context.uv_name
    source=_source(node.inputs['Vector'])
    mapping=None
    if source and source.node.type=='MAPPING':
        mapping=source.node
        if mapping.vector_type!='POINT' or any(i.is_linked for i in mapping.inputs[1:]):
            raise ValueError('Image Mapping requires constant Point settings')
        source=_source(mapping.inputs['Vector'])
        if not source:
            raise ValueError('Image Mapping requires UV input')
    if source:
        uv=source.node
        if (uv.type not in {'UVMAP','TEX_COORD'} or source.name!='UV'
                or getattr(uv,'from_instancer',False)):
            raise ValueError('Image Texture requires a UV map')
        uv_name=getattr(uv,'uv_map','') or uv_name
    if mapping or uv_name!=context.uv_name:
        context.dynamic=True
        layer=context.mesh.uv_layers.get(uv_name)
        if not layer:
            raise ValueError(f'Missing UV map {uv_name!r}')
        local=context.cache.read(context.mesh,context.obj.type!='MESH')
        if local is None:
            raise ValueError('No UV triangles')
        tc=_get(layer.uv,'vector',2)
        if mapping:
            loc,rot,scale=(i.default_value for i in mapping.inputs[1:4])
            matrix=np.array(Euler(rot).to_matrix(),np.float32)[:2,:2]
            tc=(tc*np.asarray(scale[:2],np.float32))@matrix.T+np.asarray(loc[:2],np.float32)
        if not np.isfinite(tc).all():
            raise ValueError('Non-finite mapped UV coordinates')
        context.attr_uv=tc[local[2]]
    return context.textures.read(node.image)


def _source(socket):
    """Follow reroutes and muted pass-through links with a finite depth limit."""
    for _ in range(32):
        if not socket.is_linked:
            return None
        link=socket.links[0]
        if not link.is_valid or link.is_muted:
            return None
        n=link.from_node
        if n.type=='REROUTE':
            socket=n.inputs[0]
        elif n.mute:
            wire=next((w for w in n.internal_links if w.to_socket==link.from_socket),None)
            if not wire:
                raise ValueError('Unsupported muted shader node')
            socket=wire.from_socket
        else:
            return link.from_socket
    raise ValueError('Node reroute depth limit')


class _ColorInputs:
    """Evaluate supported constant, per-object, UV image and mesh color links.

    An affine 2x2 tile represents the three corner colors exactly under
    bilinear interpolation, so all backends share the same color attribute path.
    """
    def __init__(self, warnings, textures=None, uv_name=None, obj=None, mesh=None, cache=None):
        self.warnings=warnings
        self.textures=textures
        self.uv_name=uv_name
        self.obj=obj
        self.mesh=mesh
        self.cache=cache
        self.dynamic=False
        self.image=None
        self.attribute=None
        self.attr_uv=None
        self.budget=100

    def linked(self,socket):
        self.budget-=1
        if self.budget<0:
            raise ValueError('Color graph evaluation limit')
        return _source(socket)

    def scalar(self,socket):
        output=self.linked(socket)
        if output is None:
            return socket.default_value
        node=output.node
        if node.type=='VALUE':
            return output.default_value
        if node.type=='OBJECT_INFO' and output.name=='Alpha' and self.obj is not None:
            self.dynamic=True
            return self.obj.color[3]
        raise ValueError(f'Unsupported {node.type} → {socket.name}')

    def color(self,socket,spatial=False):
        output=self.linked(socket)
        if output is None:
            return np.array(socket.default_value[:3],np.float32)
        n=output.node
        kind=n.type
        if kind=='RGB':
            return np.array(output.default_value[:3],np.float32)
        if kind=='VALUE':
            return np.full(3,output.default_value,np.float32)
        if kind=='OBJECT_INFO' and output.name=='Color' and self.obj is not None:
            self.dynamic=True
            return np.array(self.obj.color[:3],np.float32)
        if kind=='VALTORGB' and output.name=='Color':
            x=self.scalar(n.inputs['Fac'])
            return np.array(n.color_ramp.evaluate(x)[:3],np.float32)
        if kind=='TEX_IMAGE' and output.name=='Color' and spatial:
            if self.attribute or self.image is not None:
                raise ValueError('Only one spatial color source per material is supported')
            pixels,_,_=_base_map(n,self)
            self.image=n.image
            return pixels[:,:3]
        if kind in {'VERTEX_COLOR','ATTRIBUTE'} and output.name=='Color' and spatial:
            self.dynamic=True
            if kind=='ATTRIBUTE' and n.attribute_type!='GEOMETRY':
                raise ValueError('Color attributes require geometry data')
            name=n.layer_name if kind=='VERTEX_COLOR' else n.attribute_name
            attrs=self.mesh.color_attributes
            attr=attrs.get(name) if name else attrs.get(attrs.default_color_name)
            if not attr or attr.domain not in {'POINT','CORNER'}:
                raise ValueError(f'Missing point or corner color attribute {name!r}')
            if self.image or (self.attribute and self.attribute!=attr):
                raise ValueError('Only one spatial color source per material is supported')
            self.attribute=attr
            return _get(attr.data,'color',4)[:,:3]
        if kind in {'MIX','MIX_RGB'} and output.type=='RGBA':
            if kind=='MIX':
                if n.data_type!='RGBA':
                    raise ValueError('Mix requires Color data type')
                fac,a,b=n.inputs[0],n.inputs[6],n.inputs[7]
            else:
                fac,a,b=n.inputs[:3]
            f=self.scalar(fac)
            if kind=='MIX_RGB' or n.clamp_factor:
                f=max(0.,min(1.,f))
            if f==1. and n.blend_type=='MIX':
                return self.color(b,spatial)
            x=self.color(a,spatial)
            if not f:
                return x
            y=self.color(b,spatial)
            blend=n.blend_type
            if blend=='MULTIPLY':
                y=x*y
            elif blend=='ADD':
                y=x+y
            elif blend=='SUBTRACT':
                y=x-y
            elif blend=='SCREEN':
                y=1.-(1.-x)*(1.-y)
            elif blend!='MIX':
                raise ValueError(f'Unsupported color blend {blend}')
            result=(1.-f)*x+f*y
            return np.clip(result,0.,1.) if (n.use_clamp if kind=='MIX_RGB' else n.clamp_result) else result
        if kind=='INVERT':
            f=self.scalar(n.inputs['Fac'])
            x=self.color(n.inputs['Color'],spatial)
            return f+(1.-2.*f)*x
        raise ValueError(f'Unsupported {kind} → {socket.name}')

    def base(self,socket):
        rgb=self.color(socket,True)
        if rgb.ndim==1:
            return rgb,0,0
        if self.image is not None:
            w,h=self.image.size
            rgba,_,_=self.textures.read(self.image)
            if np.shares_memory(rgb,rgba):
                key=self.image
            else:
                key=None
                rgba=rgba.copy()
                rgba[:,:3]=rgb
        else:
            # Each triangle owns one 2x2 patch. A missing mixed term makes
            # bilinear texture lookup reduce to affine barycentric weights.
            local=self.cache.read(self.mesh, self.obj.type!='MESH')
            if local is None:
                raise ValueError('No color triangles')
            ids=local[1] if self.attribute.domain=='POINT' else local[2]
            count=len(ids)
            cols=min(1024,count)
            rows=(count+cols-1)//cols
            w,h=2*cols,2*rows
            if w*h+self.textures.count>16777216:
                raise ValueError('Color attributes exceed the texture atlas limit')
            if not len(rgb):
                raise ValueError('Color attribute has no data')
            rgba=np.ones((h,w,4),np.float32)
            idx=np.arange(count,dtype=np.int32)
            x,y=2*(idx%cols),2*(idx//cols)
            a,b,c=(rgb[ids[:,j]] for j in range(3))
            rgba[y,x,:3]=a
            rgba[y,x+1,:3]=b
            rgba[y+1,x,:3]=c
            rgba[y+1,x+1,:3]=b+c-a
            rgba=rgba.reshape(-1,4)
            key=None
        offset,w,h=self.textures.add(key,rgba,w,h)
        if self.attribute:
            tc=np.empty((count,3,2),np.float32)
            tc[:,:,0]=(x[:,None].astype(np.float32)+np.array([.5,1.5,.5],np.float32))/w
            tc[:,:,1]=(y[:,None].astype(np.float32)+np.array([.5,.5,1.5],np.float32))/h
            self.attr_uv=tc
        return (offset,0.,0.),w,h


def _material(mat, warnings, colors=None, source='MATERIAL'):
    width = height = 0
    base, metallic, rough = (0.8,) * 3, 0., .5
    emission, ior, transmission = (0.,) * 3, 1.5, 0.
    if mat:
        base, metallic, rough = mat.diffuse_color[:3], mat.metallic, mat.roughness
        node = _shader(mat, 'OUTPUT_MATERIAL')
        if node and source=='MATERIAL':
            def value(key, color=False):
                socket=node.inputs[key]
                try:
                    return colors.color(socket) if color else colors.scalar(socket)
                except (ValueError,TypeError,RuntimeError) as exc:
                    warnings.add(f'{exc}. Using default {key}')
                    return socket.default_value[:3] if color else socket.default_value
            if node.type in {'BSDF_PRINCIPLED','BSDF_DIFFUSE','BSDF_GLASS'}:
                socket=node.inputs['Base Color' if node.type=='BSDF_PRINCIPLED' else 'Color']
                try:
                    base,width,height=colors.base(socket)
                except (RuntimeError,ValueError,TypeError) as exc:
                    base=socket.default_value[:3]
                    # A user-chosen viewport color is more informative than a
                    # neutral fallback on a link we couldn't evaluate.
                    if max(base)-min(base)<1e-6 and max(mat.diffuse_color[:3])-min(mat.diffuse_color[:3])>1e-6:
                        base=mat.diffuse_color[:3]
                        warnings.add(f'{exc}. Using viewport material color')
                    else:
                        warnings.add(f'{exc}. Using constant Base Color')
            if node.type == 'BSDF_PRINCIPLED':
                metallic, rough, ior = value('Metallic'), value('Roughness'), value('IOR')
                transmission = value('Transmission Weight')
                emission = np.asarray(value('Emission Color',True),np.float64) * value('Emission Strength')
                if value('Alpha') != 1.:
                    warnings.add('Material alpha treated as opaque')
                supported={'Base Color','Metallic','Roughness','IOR','Transmission Weight','Emission Color','Emission Strength','Alpha'}
                if any(socket.is_linked and socket.name not in supported for socket in node.inputs):
                    warnings.add('Additional linked BSDF inputs ignored')
            elif node.type in {'BSDF_DIFFUSE', 'BSDF_GLASS', 'EMISSION'}:
                metallic, ior = 0., 1.
                if node.type == 'EMISSION':
                    emission, base = np.asarray(value('Color',True),np.float64) * value('Strength'), (0.,) * 3
                elif node.type == 'BSDF_GLASS':
                    ior, transmission = value('IOR'), 1.
            else:
                warnings.add(f'{node.type} uses viewport material values')
    if source=='OBJECT':
        base=colors.obj.color[:3]
    return (*base, metallic, *emission, rough, ior, transmission, width, height)


def _world(world, warnings):
    if not world:
        return (0., 0., 0.)
    bg = _shader(world, 'OUTPUT_WORLD')
    if bg and bg.type == 'BACKGROUND':
        inputs=_ColorInputs(warnings)
        try:
            return np.asarray(inputs.color(bg.inputs['Color']),np.float64)*inputs.scalar(bg.inputs['Strength'])
        except (ValueError,RuntimeError,TypeError) as exc:
            warnings.add(f'{exc}. Using constant world defaults')
        return np.array(bg.inputs['Color'].default_value[:3]) * bg.inputs['Strength'].default_value
    if bg:
        warnings.add('World uses constant viewport color')
    return world.color[:]


def _camera(scene, w, h, warnings):
    obj = scene.camera
    if not obj or obj.type != 'CAMERA' or obj.data.type not in {'PERSP', 'ORTHO'}:
        raise ValueError('Select a perspective or orthographic camera')
    camera = obj.data
    ortho = camera.type == 'ORTHO'
    rotation = obj.matrix_world.to_quaternion()
    def point(p):
        q = Vector((p.x, p.y, 0.)) if ortho else p / abs(p.z)
        return rotation @ q
    _, br, bl, tl = [point(p) for p in camera.view_frame(scene=scene)]
    if camera.dof.use_dof:
        warnings.add('Depth of field ignored')
    return np.array([*obj.matrix_world.translation, ortho, *bl, camera.clip_start,
                     *((br - bl) / w), camera.clip_end, *((tl - bl) / h),
                     scene.render.film_transparent, *_world(scene.world, warnings), 0.,
                     *(rotation @ Vector((0., 0., -1.))), 0.], np.float32)


def _light(light, transform, warnings):
    u = v = Vector((0., 0., 0.))
    pos = transform.translation
    power = np.array(light.color) * light.energy * (2. ** getattr(light, 'exposure', 0.))
    if light.type == 'SUN':
        kind = 1
        pos = transform.col[2].xyz.normalized()
    elif light.type == 'AREA':
        kind = 2
        if light.shape not in {'RECTANGLE', 'SQUARE'}:
            warnings.add('Round area lights approximated by rectangles')
        u = transform.col[0].xyz * light.size
        v = transform.col[1].xyz * (light.size_y if light.shape in {'RECTANGLE','ELLIPSE'} else light.size)
        if u.cross(v).dot(transform.col[2].xyz) < 0:
            v = -v
        power /= math.pi * max(u.cross(v).length, 1.e-10)
    else:
        if light.type != 'POINT':
            warnings.add('Spot lights approximated by points')
        kind = 0
        power /= 4 * math.pi
    return (*pos, kind, *power, 0., *u, 0., *v, 0.)


def _get(collection, prop, width, dtype=np.float32):
    array = np.empty(len(collection) * width, dtype=dtype)
    collection.foreach_get(prop, array)
    return array.reshape(-1, width)


def _attribute(mesh, key, domain, kind):
    attr = mesh.attributes.get(key)
    if attr and attr.domain == domain and attr.data_type == kind:
        return attr.data
    return None


class _MeshCache:
    """Local mesh attributes from one evaluation, at most 16 MiB of array data."""
    def __init__(self):
        self.meshes = {}
        self.remaining = 16 * 1024 * 1024

    def read(self, mesh, temporary):
        # Never retain an instance iterator element or cache a to_mesh() result.
        # Evaluated mesh identity separates different modifiers of the same source.
        key = None if temporary else mesh.as_pointer()
        if key in self.meshes:
            return self.meshes[key]
        mesh.calc_loop_triangles()
        t = mesh.loop_triangles
        if not len(t):
            return None
        # Blender's bulk attribute access is contiguous. Derive the vertex and
        # material IDs from actual tessellated corners, also for quads and n-gons.
        positions = _attribute(mesh, 'position', 'POINT', 'FLOAT_VECTOR')
        verts = (_get(positions, 'vector', 3) if positions is not None
                 else _get(mesh.vertices, 'co', 3))
        loops = _get(t, 'loops', 3, np.int32)
        corners = _attribute(mesh, '.corner_vert', 'CORNER', 'INT')
        if corners is not None:
            vertices = _get(corners, 'value', 1, np.int32).ravel()
            ids = vertices[loops]
        else:
            ids = _get(t, 'vertices', 3, np.int32)
        faces = _attribute(mesh, 'material_index', 'FACE', 'INT')
        if faces is not None and hasattr(mesh, 'loop_triangle_polygons'):
            by_face = _get(faces, 'value', 1, np.int32).ravel()
            polygons = _get(mesh.loop_triangle_polygons, 'value', 1, np.int32).ravel()
            mat_ids = by_face[polygons]
        elif mesh.attributes.get('material_index') is None:
            mat_ids = np.zeros(len(t), np.int32)
        else:
            mat_ids = _get(t, 'material_index', 1, np.int32).ravel()
        arrays = verts, ids, loops, _get(mesh.corner_normals, 'vector', 3), mat_ids
        size = sum(a.nbytes for a in arrays)
        if key is not None and len(self.meshes) < 1024 and size <= self.remaining:
            self.meshes[key] = arrays
            self.remaining -= size
        return arrays


def _triangles(mesh, matrix, slots, uv_layer, topology=None, cache=None, temporary=False, dest=None):
    local = (cache or _MeshCache()).read(mesh, temporary)
    if local is None:
        return None
    positions, ids, loops, local_normals, mat_ids = local
    world = np.asarray(matrix, dtype=np.float32)
    transform = world[:3, :3]
    normal_matrix = np.linalg.inv(transform)
    verts = positions @ transform.T + world[:3, 3]
    normals = local_normals @ normal_matrix
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1.e-20)
    if np.linalg.det(transform) < 0:
        ids, loops = ids[:, ::-1], loops[:, ::-1]
    out = (dest[:len(ids)] if dest is not None and len(dest) >= len(ids)
           else np.empty((len(ids), 24), np.float32))
    out[:, 19:] = 0
    out[:, :9] = np.take(verts, ids, axis=0, mode='clip').reshape(-1, 9)
    out[:, 9:18] = np.take(normals, loops, axis=0, mode='clip').reshape(-1, 9)
    out[:, 18] = slots[0] if len(slots) == 1 else np.take(slots, mat_ids, mode='clip')
    if topology is not None:
        # Hash connectivity in actual trace order, including mirrored winding.
        topology.update(np.asarray((len(verts),len(ids)),dtype=np.int64))
        topology.update(np.ascontiguousarray(ids))
        topology.update(np.ascontiguousarray(loops))
        topology.update(np.ascontiguousarray(mat_ids))
    uv = None
    if uv_layer is not None:
        # Loop (corner) indexing preserves UV seams and reversed winding.
        uv = _get(uv_layer.uv, 'vector', 2)[loops].reshape(-1,6)
        if not np.isfinite(uv).all():
            raise ValueError('Mesh contains invalid UV coordinates')
    return out, uv


def _source_id(obj):
    if obj is None:
        return None
    original = obj.original
    return (original.name_full,getattr(original,'session_uid',None))


def _reserve(depsgraph):
    # A cheap size pass avoids building a second frame-sized array to concatenate.
    # Curves and other temporary meshes must be converted only once.
    count = 0
    for instance in depsgraph.object_instances:
        obj = instance.object
        if not instance.show_self or (obj.hide_render and not instance.is_instance):
            continue
        if obj.type == 'MESH' and obj.data:
            count += len(obj.data.loop_triangles)
        elif obj.type in {'CURVE', 'FONT', 'SURFACE', 'META'}:
            return None
    return np.empty((count, 24), np.float32)


def collect(depsgraph, width, height):
    scene = depsgraph.scene_eval
    settings = scene.astra
    topology = None
    if settings.device == 'DLSS':
        import hashlib
        topology = hashlib.blake2b(digest_size=24)
    warnings = set()
    cam = _camera(scene, width, height, warnings)
    source=getattr(settings,'color_source','MATERIAL')
    materials = [_material(None, warnings)]
    indices = {}
    textures = _Textures()
    cache = _MeshCache()
    uv_chunks = []
    tri = _reserve(depsgraph)
    ntri = 0
    lights, triangles = [], []
    for instance in depsgraph.object_instances:
        obj = instance.object
        if not instance.show_self or (obj.hide_render and not instance.is_instance):
            continue
        transform = instance.matrix_world
        if obj.type == 'LIGHT':
            lights.append(_light(obj.data, transform, warnings))
        elif obj.type in {'MESH', 'CURVE', 'FONT', 'SURFACE', 'META'}:
            temporary = obj.type != 'MESH'
            mesh = obj.to_mesh() if temporary else obj.data
            try:
                if not mesh:
                    continue
                layer = next((uv for uv in mesh.uv_layers if uv.active_render),None)
                uv_name = layer.name if layer else None
                slots = []
                textured = False
                attr_coords=[]
                assigned=[entry.material for entry in obj.material_slots]
                if not assigned and source=='OBJECT':
                    assigned=[None]
                for m in assigned:
                    if not m and source!='OBJECT':
                        slots.append(0)
                        continue
                    key=(m,uv_name,tuple(obj.color[:3]) if source=='OBJECT' else None)
                    if key in indices:
                        index=indices[key]
                        textured |= bool(materials[index][10])
                    else:
                        index=len(materials)
                        colors=_ColorInputs(warnings,textures,uv_name,obj,mesh,cache)
                        materials.append(_material(m,warnings,colors,source))
                        if not colors.dynamic:
                            indices[key]=index
                        if colors.attr_uv is not None and materials[index][10]:
                            attr_coords.append((index,colors.attr_uv))
                        else:
                            textured |= bool(materials[index][10])
                    slots.append(index)
                if topology is not None:
                    identity = (_source_id(obj),_source_id(obj.original.data),
                                _source_id(instance.parent),tuple(instance.persistent_id),
                                bool(instance.is_instance),int(instance.random_id))
                    topology.update(repr(identity).encode('utf8','surrogatepass'))
                chunk = _triangles(mesh,transform,slots or [0],layer if textured else None,
                                   topology,cache,temporary,tri[ntri:] if tri is not None else None)
                if chunk is not None:
                    geometry,uv = chunk
                    if attr_coords:
                        if uv is None:
                            uv=np.zeros((len(geometry),6),np.float32)
                        mirrored=transform.to_3x3().determinant()<0
                        for index,tc in attr_coords:
                            if mirrored:
                                tc=tc[:,::-1]
                            mask=geometry[:,18]==index
                            uv[mask]=tc.reshape(-1,6)[mask]
                    if tri is not None and ntri + len(geometry) > len(tri):
                        # Handle different counts across iterator passes safely.
                        triangles.append(tri[:ntri])
                        tri = None
                    if tri is None:
                        triangles.append(geometry)
                    if uv is not None:
                        uv_chunks.append((ntri,uv))
                    ntri += len(geometry)
            except np.linalg.LinAlgError:
                warnings.add('Skipped singular object transform')
            finally:
                if temporary:
                    obj.to_mesh_clear()
        elif obj.type in {'VOLUME', 'POINTCLOUD', 'GREASEPENCIL', 'CURVES'}:
            warnings.add(f'Skipped {obj.type}')
    if tri is not None:
        tri = tri[:ntri]
    elif len(triangles) == 1:
        tri = triangles[0]
    else:
        tri = np.concatenate(triangles) if triangles else np.empty((0, 24), np.float32)
    coords = None
    if textures.count:
        coords = np.zeros((ntri,6),np.float32)
        for start,uv in uv_chunks:
            coords[start:start+len(uv)] = uv
    packed=textures.packed()
    material_data=np.array(materials,np.float32)
    if topology is not None:
        # Camera or mesh motion alone keeps history. Changes in exported
        # colors, texels, UVs or material assignment invalidate old radiance.
        topology.update(material_data)
        topology.update(np.ascontiguousarray(tri[:,18]))
        topology.update(cam[16:19])
        if packed is not None:
            topology.update(packed)
            topology.update(coords)
    history = {} if topology is None else dict(topology=topology.digest(),
                                              view_layer=depsgraph.view_layer.name)
    return dict(cam=cam, tri=tri, uv=coords, tex=packed, mat=material_data,
                light=np.array(lights, np.float32).reshape(-1, 16),
                w=width, h=height, samples=settings.samples, bounces=settings.bounces,
                seed=settings.seed, threads=settings.threads, tile=settings.tile, **history), warnings
