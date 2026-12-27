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


def _material(mat, warnings):
    base, metallic, rough = (0.8,) * 3, 0., .5
    emission, ior, transmission = (0.,) * 3, 1.5, 0.
    if mat:
        base, metallic, rough = mat.diffuse_color[:3], mat.metallic, mat.roughness
        node = _shader(mat, 'OUTPUT_MATERIAL')
        if node:
            if any(socket.is_linked for socket in node.inputs):
                warnings.add('Linked shader parameters use constant socket defaults')
            def value(key):
                return node.inputs[key].default_value
            if node.type == 'BSDF_PRINCIPLED':
                base = value('Base Color')[:3]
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
    return (*base, metallic, *emission, rough, ior, transmission, 0., 0.)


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


def _triangles(mesh, matrix, slots):
    mesh.calc_loop_triangles()
    t = mesh.loop_triangles
    if not len(t):
        return None
    world = np.asarray(matrix, dtype=np.float32)
    transform = world[:3, :3]
    normal_matrix = np.linalg.inv(transform)
    verts = _get(mesh.vertices, 'co', 3) @ transform.T + world[:3, 3]
    ids = _get(t, 'vertices', 3, np.int32)
    loops = _get(t, 'loops', 3, np.int32)
    normals = _get(mesh.corner_normals, 'vector', 3) @ normal_matrix
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1.e-20)
    if np.linalg.det(transform) < 0:
        ids, loops = ids[:, ::-1], loops[:, ::-1]
    out = np.zeros((len(t), 24), np.float32)
    out[:, :9] = verts[ids].reshape(-1, 9)
    out[:, 9:18] = normals[loops].reshape(-1, 9)
    mat_ids = _get(t, 'material_index', 1, np.int32).ravel()
    out[:, 18] = np.take(slots, mat_ids, mode='clip')
    return out


def collect(depsgraph, width, height):
    scene = depsgraph.scene_eval
    settings = scene.astra
    warnings = set()
    cam = _camera(scene, width, height, warnings)
    materials = [_material(None, warnings)]
    indices = {None: 0}
    lights, triangles = [], []
    for instance in depsgraph.object_instances:
        obj = instance.object
        if not instance.show_self or (obj.hide_render and not instance.is_instance):
            continue
        transform = instance.matrix_world
        if obj.type == 'LIGHT':
            lights.append(_light(obj.data, transform, warnings))
        elif obj.type in {'MESH', 'CURVE', 'FONT', 'SURFACE', 'META'}:
            slots = []
            for entry in obj.material_slots:
                m = entry.material
                if m not in indices:
                    indices[m] = len(materials)
                    materials.append(_material(m, warnings))
                slots.append(indices[m])
            temporary = obj.type != 'MESH'
            mesh = obj.to_mesh() if temporary else obj.data
            try:
                if mesh:
                    chunk = _triangles(mesh, transform, slots or [0])
                    if chunk is not None:
                        triangles.append(chunk)
            except np.linalg.LinAlgError:
                warnings.add('Skipped singular object transform')
            finally:
                if temporary:
                    obj.to_mesh_clear()
        elif obj.type in {'VOLUME', 'POINTCLOUD', 'GREASEPENCIL', 'CURVES'}:
            warnings.add(f'Skipped {obj.type}')
    tri = np.concatenate(triangles) if triangles else np.empty((0, 24), np.float32)
    return dict(cam=cam, tri=tri, mat=np.array(materials, np.float32),
                light=np.array(lights, np.float32).reshape(-1, 16),
                w=width, h=height, samples=settings.samples, bounces=settings.bounces,
                seed=settings.seed, threads=settings.threads, tile=settings.tile), warnings
