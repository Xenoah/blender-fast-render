# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender registration, device diagnostics and final-frame hand-off."""
import textwrap
import time
import traceback

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty

from . import cpu, dlss, export, gl, temporal, viewport, vulkan

ID = 'ASTRA_ULTRA'
_status = {}
_compat = []


def check(device, refresh=False, scene=None):
    if refresh:
        _status.pop(device, None)
    if device not in _status:
        try:
            cpu.library()
            if device == 'GL':
                result = gl.probe()
            elif device in {'RTX','VULKAN'}:
                result = vulkan.probe(nvidia=device=='RTX')
            elif device == 'DLSS':
                try:
                    gpu = vulkan.info(nvidia=True)
                    render = scene.render
                    w = render.resolution_x * render.resolution_percentage // 100
                    h = render.resolution_y * render.resolution_percentage // 100
                    result = dlss.probe(gpu['uuid'], w, h)
                except Exception as exc:
                    result = (False, 'DLSS requires Vulkan RTX and the optional NGX adapter | ' + str(exc))
            else:
                result = (True, 'Rust CPU / x86-64')
        except Exception as exc:
            result = (False, str(exc))
        _status[device] = result
    return _status[device]


def _redraw_previews(self, context):
    # Blender property updates can run outside the active viewport.
    scene = self.id_data
    if scene:
        scene.update_tag()


class AstraOptions(bpy.types.PropertyGroup):
    device: EnumProperty(
        name="Device", default='CPU', items=[
            ('CPU', "CPU", "Rust / BVH path tracer"),
            ('GL', "OpenGL", "OpenGL 4.3 compute shaders via EGL or WGL"),
            ('RTX', "NVIDIA RTX · Vulkan", "Requires NVIDIA RTX with KHR ray query"),
            ('VULKAN', "Vulkan · Ray Query", "Any compatible Vulkan 1.2 GPU or software driver"),
            ('DLSS', "RTX + DLSS SR · Optional", "Requires a separately built NVIDIA NGX adapter"),
        ])
    color_source: EnumProperty(
        name="Color Source", update=_redraw_previews, default='MATERIAL', items=[
            ('MATERIAL', "Material", "Read shader colors, supported node links and textures"),
            ('VIEWPORT', "Viewport", "Use the material Viewport Display color"),
            ('OBJECT', "Object", "Use the object Viewport Display color")])
    incremental: BoolProperty(name="Incremental CPU", default=True,
        description="Reuse exact fixed samples. Track affected pixels after material changes. Up to 256 MiB")
    samples: IntProperty(name="Samples", default=16, min=1, max=65536, soft_max=256)
    bounces: IntProperty(name="Max Bounces", default=3, min=0, max=32, soft_max=12)
    seed: IntProperty(name="Seed", default=42, min=0)
    threads: IntProperty(name="Threads", default=0, min=0, max=256,
                         description="0 detects available parallelism")
    preview_width: IntProperty(name="Preview Size", update=_redraw_previews, default=512, min=128, max=2048,
        description="Maximum length of the larger preview dimension in pixels")
    preview_samples: IntProperty(name="Preview Samples", update=_redraw_previews, default=8, min=1, max=4096)
    preview_bounces: IntProperty(name="Preview Bounces", update=_redraw_previews, default=2, min=0, max=32)
    tile: IntProperty(name="Tile Size", default=16, min=4, max=128)
    sampling: EnumProperty(
        name="CPU Sampling", default='FIXED', items=[
            ('FIXED', "Fixed", "Trace all samples, no filtering"),
            ('GUIDED', "Adaptive + Filter", "Stop converged pixels early and apply an edge-aware filter. May soften detail"),
            ('ADAPTIVE', "Adaptive", "Stop converged pixels early. No spatial filtering")])
    min_samples: IntProperty(name="Minimum Samples", default=4, min=2, max=65536, soft_max=32)
    noise: FloatProperty(name="Noise Threshold", default=.24, min=.001, max=1., precision=3,
        description="Estimated standard error relative to brightness plus a dark-region floor")
    reuse_bvh: BoolProperty(name="Reuse CPU BVH", default=True,
        description="Keep one bounded geometry cache. Recheck positions before every reuse")
    exact_shadows: BoolProperty(name="Sample all lights", default=False,
        description="Trace a shadow ray for every light on CPU. Reduces noise in multi-light scenes")
    fallback: BoolProperty(name="Allow CPU fallback", default=False,
                           description="If the selected backend fails, report it and render on CPU")


class ASTRA_OT_probe(bpy.types.Operator):
    bl_idname = "astra.probe"
    bl_label = "Check device"

    def execute(self, context):
        ready, message = check(context.scene.astra.device, True, context.scene)
        self.report({'INFO' if ready else 'WARNING'}, message)
        return {'FINISHED'}


class ASTRA_OT_preview(bpy.types.Operator):
    bl_idname = "astra.live_preview"
    bl_label = "Live Preview · CPU"
    bl_description = "Switch the largest 3D viewport to Rendered shading. Press Z to switch back"

    def execute(self, context):
        areas = [a for a in context.screen.areas if a.type == 'VIEW_3D']
        if not areas:
            self.report({'WARNING'}, "Open a 3D viewport first")
            return {'CANCELLED'}
        area = max(areas, key=lambda a: a.width*a.height)
        area.spaces.active.shading.type = 'RENDERED'
        area.tag_redraw()
        return {'FINISHED'}


class ASTRA_PT_render(bpy.types.Panel):
    bl_label = "blender-fast-render"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'render'

    @classmethod
    def poll(cls, context):
        return context.engine == ID

    def draw(self, context):
        ui = self.layout
        a = context.scene.astra
        ui.prop(a, "device")
        if a.device != 'CPU' and a.device not in _status:
            ui.label(text={'GL':'OpenGL 4.3 compute required',
                           'VULKAN':'Vulkan 1.2 + KHR ray query',
                           'RTX':'NVIDIA RTX + KHR ray query',
                           'DLSS':'Requires optional NGX adapter'}[a.device])
        else:
            ready, message = check(a.device)
            box = ui.box()
            box.alert = not ready
            for part in message.split(' | '):
                for line in textwrap.wrap(part, width=max(18, int(context.region.width / 8) - 7)):
                    box.label(text=line)
        ui.operator('astra.probe', icon='FILE_REFRESH')
        if a.device != 'CPU':
            ui.prop(a, "fallback")
        ui.use_property_split = True
        ui.prop(a,'color_source')
        if context.scene.render.image_settings.color_mode=='BW':
            ui.label(text="Output is B&W. Select RGB or RGBA",icon='ERROR')
            ui.prop(context.scene.render.image_settings,'color_mode')
        adaptive = a.device == 'CPU' and a.sampling != 'FIXED'
        if a.device == 'CPU':
            ui.prop(a, "sampling")
        ui.prop(a, "samples", text="Max Samples" if adaptive else "Samples")
        if adaptive:
            ui.prop(a, "min_samples")
            ui.prop(a, "noise")
            if a.min_samples >= a.samples:
                ui.label(text="All samples will be used", icon='INFO')
            if a.sampling == 'GUIDED':
                ui.label(text="Filter may soften detail", icon='INFO')
        ui.prop(a, "bounces")
        ui.prop(a, "seed")
        if a.device == 'CPU' or a.fallback:
            ui.prop(a, 'threads')
            ui.prop(a, 'tile')
            ui.prop(a, 'exact_shadows')
            ui.prop(a, 'reuse_bvh')
            if a.device=='CPU' and not adaptive:
                ui.prop(a,'incremental')
        ui.prop(context.scene.render, 'film_transparent')
        live = ui.box()
        live.operator('astra.live_preview', icon='SHADING_RENDERED')
        live.prop(a, 'preview_width')
        live.prop(a, 'preview_samples')
        live.prop(a, 'preview_bounces')


class AstraEngine(bpy.types.RenderEngine):
    bl_idname = ID
    bl_label = 'blender-fast-render'
    bl_use_preview = False
    bl_use_shading_nodes_custom = False

    def view_update(self, context, depsgraph):
        if hasattr(self, '_live'):
            self._live.invalidate()
        self.tag_redraw()

    def view_draw(self, context, depsgraph):
        if not hasattr(self, '_live'):
            self._live = viewport.Preview()
        self._live.draw(self, context, depsgraph)

    def render(self, depsgraph):
        start = time.perf_counter()
        dlss_active = False
        committed = False
        commit = None
        try:
            scene = depsgraph.scene_eval
            a, render = scene.astra, scene.render
            dlss_active = a.device == 'DLSS'
            if not dlss_active:
                temporal.clear()
            if render.use_border or render.use_multiview:
                raise ValueError("Disable Render Region and Multi-View for blender-fast-render")
            w = max(1, render.resolution_x * render.resolution_percentage // 100)
            h = max(1, render.resolution_y * render.resolution_percentage // 100)
            self.update_stats("blender-fast-render", "Collecting evaluated scene")
            data, warnings = export.collect(depsgraph, w, h)
            data['exact_shadows'] = a.exact_shadows
            data['reuse_bvh'] = a.reuse_bvh
            if a.device == 'CPU':
                data.update(sampling=a.sampling,min_samples=a.min_samples,noise=a.noise,incremental=a.incremental)
            for warning in sorted(warnings):
                self.report({'WARNING'}, "blender-fast-render | " + warning)
            converted = time.perf_counter()
            device = a.device

            label = 'max spp' if data.get('sampling','FIXED') != 'FIXED' else 'spp'
            def progress(fraction):
                self.update_progress(fraction)
                self.update_stats("blender-fast-render " + device, f"{a.samples} {label}   {fraction:.0%}")
                return self.test_break()

            if progress(0.0):
                return
            try:
                ready, message = check(device, refresh=dlss_active, scene=scene)
                if not ready:
                    raise RuntimeError(message)
                if device == 'GL':
                    print("blender-fast-render GL device:", message, flush=True)
                    if 'software' in message.lower() or 'llvmpipe' in message.lower():
                        self.report({'WARNING'}, 'OpenGL uses software rendering: ' + message)
                    rgba = gl.render(data, progress)
                elif device in {'RTX','VULKAN'}:
                    if 'Software CPU' in message:
                        self.report({'WARNING'}, 'Vulkan uses software rendering: ' + message)
                    rgba = vulkan.render(data, progress, nvidia=device=='RTX')
                elif dlss_active:
                    rgba, commit = vulkan.render_dlss(scene, data, progress)
                else:
                    rgba = cpu.render(data, progress)
            except InterruptedError:
                raise
            except Exception as exc:
                if not a.fallback or device == 'CPU':
                    raise
                self.report({'WARNING'}, f"blender-fast-render {device} unavailable: {exc}. Falling back to CPU")
                device = 'CPU'
                rgba = cpu.render(data, progress)
            if self.test_break():
                return
            traced = time.perf_counter()
            reused=data.get('stats',{}).get('reused_samples',0)
            if reused:
                self.update_stats('blender-fast-render',f"Incremental CPU · {reused:,} samples reused")
            result = self.begin_result(0, 0, w, h)
            try:
                render_pass = result.layers[0].passes['Combined']
                if hasattr(render_pass.rect, "foreach_set"):
                    render_pass.rect.foreach_set(rgba.ravel())
                else:
                    render_pass.rect = rgba.reshape(-1, 4)
            except Exception:
                self.end_result(result, cancel=True)
                raise
            self.end_result(result)
            if commit:
                committed = commit()
            end = time.perf_counter()
            print(f"blender-fast-render {device} | {w}x{h} {a.samples} {label} | "
                  f"{len(data['tri'])} tris | export {converted-start:.4f}s | "
                  f"backend {traced-converted:.4f}s | write {end-traced:.4f}s", flush=True)
        except InterruptedError:
            self.update_stats("blender-fast-render", "Cancelled")
        except Exception as exc:
            traceback.print_exc()
            self.report({'ERROR'}, "blender-fast-render | " + str(exc))
        finally:
            if dlss_active and not committed:
                temporal.clear()
                dlss.shutdown()


_CLASSES = (AstraOptions, AstraEngine, ASTRA_OT_probe, ASTRA_OT_preview, ASTRA_PT_render)


def register():
    if hasattr(bpy.types.Scene, 'astra'):
        raise RuntimeError("Disable the older Astra add-on and restart Blender before enabling blender-fast-render")
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.astra = PointerProperty(type=AstraOptions)
    for panel in bpy.types.Panel.__subclasses__():
        engines = getattr(panel, 'COMPAT_ENGINES', None)
        name = panel.__name__
        if not isinstance(engines, set) or ID in engines:
            continue
        if name in {'DATA_PT_light', 'DATA_PT_preview', 'DATA_PT_camera_dof',
                    'DATA_PT_camera_dof_aperture', 'RENDER_PT_stereoscopy', 'RENDER_PT_output_views'}:
            continue
        supported = name.startswith(('DATA_PT_', 'OUTPUT_PT_', 'RENDER_PT_color_management',
                                     'SCENE_PT_', 'WORLD_PT_', 'MATERIAL_PT_'))
        output = getattr(panel, 'bl_context', '') == 'output'
        if (('BLENDER_RENDER' in engines and (supported or output))
                or name in {'EEVEE_MATERIAL_PT_context_material', 'EEVEE_MATERIAL_PT_surface',
                            'EEVEE_WORLD_PT_surface', 'DATA_PT_EEVEE_light'}):
            engines.add(ID)
            _compat.append(engines)


def unregister():
    viewport.shutdown()
    temporal.clear()
    dlss.shutdown()
    cpu.clear_cache()
    _status.clear()
    for engines in _compat:
        engines.discard(ID)
    _compat.clear()
    del bpy.types.Scene.astra
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
