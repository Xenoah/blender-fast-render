# SPDX-License-Identifier: GPL-3.0-or-later
"""Flatten the evaluated Blender dependency graph into the Rust/GL wire layout."""
import math
from mathutils import Vector
import numpy as np


def _shader(datablock, output):
    if not datablock or not datablock.use_nodes or not datablock.node_tree:
        return None
    tree = datablock.node_tree
    active = next((n for n in tree.nodes if n.type == output and n.is_active_output), None)
    if active and active.inputs['Surface'].is_linked:
        return active.inputs['Surface'].links[0].from_node
    return None


class _Textures:
    """Deduplicated, bottom-up RGBA atlas. Texel offsets are exact float32 integers."""
    def __init__(self):
        self.cache = {}
        self.parts = []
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
        descriptor = (self.count,w,h)
        self.cache[image] = descriptor
        self.parts.append(rgba)
        self.count += n
        return descriptor

    def packed(self):
        if not self.parts:
            return None
        return self.parts[0] if len(self.parts)==1 else np.concatenate(self.parts)


def _base_map(socket, textures, uv_name, warnings):
    link = socket.links[0]
    node = link.from_node
    if node.type != 'TEX_IMAGE' or link.from_socket.name != 'Color':
        raise ValueError('Base Color requires a direct Image Texture Color link')
    if not uv_name:
        raise ValueError('Missing render UV map')
    if node.projection != 'FLAT' or node.extension != 'REPEAT':
        raise ValueError('Image textures require Flat projection and Repeat extension')
    if node.interpolation != 'Linear':
        warnings.add('Image textures use bilinear filtering')
    vector = node.inputs['Vector']
    if vector.is_linked:
        source = vector.links[0]
        mapping = source.from_node
        if mapping.type not in {'UVMAP','TEX_COORD'} or source.from_socket.name != 'UV':
            raise ValueError('Image Texture requires the active render UV map')
        if getattr(mapping,'from_instancer',False) or getattr(mapping,'uv_map','') not in ('',uv_name):
            raise ValueError('Only the active render UV map is supported')
    return textures.read(node.image)


def _material(mat, warnings, textures=None, uv_name=None):
    width = height = 0
    base, metallic, rough = (0.8,) * 3, 0., .5
    emission, ior, transmission = (0.,) * 3, 1.5, 0.
    if mat:
        base, metallic, rough = mat.diffuse_color[:3], mat.metallic, mat.roughness
        node = _shader(mat, 'OUTPUT_MATERIAL')
        if node:
            if any(socket.is_linked and not (node.type == 'BSDF_PRINCIPLED'
                                                and socket.name == 'Base Color')
                   for socket in node.inputs):
                warnings.add('Linked shader parameters use constant socket defaults')
            def value(key):
                return node.inputs[key].default_value
            if node.type == 'BSDF_PRINCIPLED':
                base = value('Base Color')[:3]
                color = node.inputs['Base Color']
                if color.is_linked:
                    try:
                        offset,width,height = _base_map(color,textures,uv_name,warnings)
                        base = (offset,0.,0.)
                    except (RuntimeError,ValueError,TypeError) as exc:
                        warnings.add(f'{exc}. Using constant Base Color')
                metallic, rough, ior = value('Metallic'), value('Roughness'), value('IOR')
                transmission = value('Transmission Weight')
                emission = np.array(value('Emission Color')[:3]) * value('Emission Strength')
                if value('Alpha') != 1.:
                    warnings.add('Material alpha treated as opaque')
            elif node.type in {'BSDF_DIFFUSE', 'BSDF_GLASS', 'EMISSION'}:
                base = value('Color')[:3]
                metallic, ior = 0., 1.
                if node.type == 'EMISSION':
                    emission, base = np.array(base) * value('Strength'), (0.,) * 3
                elif node.type == 'BSDF_GLASS':
                    ior, transmission = value('IOR'), 1.
            else:
                warnings.add(f'{node.type} uses viewport material values')
    return (*base, metallic, *emission, rough, ior, transmission, width, height)


def _world(world, warnings):
    if not world:
        return (0., 0., 0.)
    bg = _shader(world, 'OUTPUT_WORLD')
    if bg and bg.type == 'BACKGROUND':
        if any(inp.is_linked for inp in bg.inputs):
            warnings.add('Linked world settings use constant defaults')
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
                for entry in obj.material_slots:
                    m = entry.material
                    if not m:
                        slots.append(0)
                        continue
                    key = (m,uv_name)
                    if key not in indices:
                        indices[key] = len(materials)
                        materials.append(_material(m,warnings,textures,uv_name))
                    index = indices[key]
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
    history = {} if topology is None else dict(topology=topology.digest(),
                                              view_layer=depsgraph.view_layer.name)
    return dict(cam=cam, tri=tri, uv=coords, tex=textures.packed(), mat=np.array(materials, np.float32),
                light=np.array(lights, np.float32).reshape(-1, 16),
                w=width, h=height, samples=settings.samples, bounces=settings.bounces,
                seed=settings.seed, threads=settings.threads, tile=settings.tile, **history), warnings
