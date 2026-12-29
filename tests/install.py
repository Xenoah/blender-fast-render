# SPDX-License-Identifier: GPL-3.0-or-later
"""Install from Disk in an isolated Blender user profile, then test real operators."""
import sys
from pathlib import Path
import bpy
import numpy as np

package = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
assert package.is_file()
module = 'blender_fast_render'
op = bpy.ops.preferences
assert 'FINISHED' in op.addon_install(filepath=str(package), overwrite=True)
assert 'FINISHED' in op.addon_enable(module=module)
import blender_fast_render
from blender_fast_render import engine, cpu
print("Installed at", blender_fast_render.__file__)
assert Path(blender_fast_render.__file__).resolve().parent.parent in [
    Path(s).resolve() for s in bpy.utils.script_paths(subdir='addons')]
assert blender_fast_render.bl_info['version'] == (1, 0, 0)
assert bpy.context.scene.astra.device == 'CPU'
assert cpu.library().astra_version() == 0x01000001
assert 'FINISHED' in op.addon_disable(module=module)
assert not hasattr(bpy.types.Scene, 'astra')
assert 'FINISHED' in op.addon_enable(module=module)

scene = bpy.context.scene
scene.render.engine = engine.ID
r, a = scene.render, scene.astra
panels = {p.__name__: p for p in bpy.types.Panel.__subclasses__()}
for name in ['RENDER_PT_format', 'RENDER_PT_output', 'DATA_PT_lens', 'DATA_PT_EEVEE_light',
             'EEVEE_MATERIAL_PT_surface', 'EEVEE_WORLD_PT_surface']:
    if name in panels:
        assert engine.ID in panels[name].COMPAT_ENGINES, name
assert engine.ASTRA_PT_render.poll(bpy.context)
r.resolution_x, r.resolution_y, r.resolution_percentage = 113, 81, 100
a.threads, a.samples, a.bounces = 4, 4, 2
r.film_transparent = True
r.image_settings.file_format = 'OPEN_EXR'
r.image_settings.color_mode = 'RGBA'
r.image_settings.color_depth = '32'
out = package.parent / 'test-install'
out.mkdir(exist_ok=True)


def render(stem):
    r.filepath = str(out / (stem + '.exr'))
    assert 'FINISHED' in bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(r.filepath, check_existing=False)
    try:
        assert list(img.size) == [113, 81]
        pixels = np.empty((81, 113, 4), np.float32)
        img.pixels.foreach_get(pixels.ravel())
        assert np.isfinite(pixels).all()
        assert not pixels[0, 0].any()
        assert pixels[40, 56, 3] > 0.99
        assert pixels[:, :, :3].max() > 0.05
        assert ((pixels[:, :, 3] > 0.) & (pixels[:, :, 3] < 1.)).any()
        return pixels
    finally:
        bpy.data.images.remove(img)


assert bpy.ops.astra.probe() == {'FINISHED'}
base = render('default')
a.device = 'DLSS'
assert bpy.ops.astra.probe() == {'FINISHED'}
assert not engine.check('DLSS')[0]
assert not a.fallback
try:
    status = bpy.ops.render.render()
    assert status == {'CANCELLED'}, status
except RuntimeError as exc:
    assert 'DLSS' in str(exc) or 'NGX' in str(exc), str(exc)
a.fallback = True
assert np.array_equal(base, render('explicit-fallback'))
a.device = 'CPU'
a.fallback = False
scene.camera.data.type = 'ORTHO'
scene.camera.data.ortho_scale = 7.0
assert not np.array_equal(base, render('ortho'))
print("PASS install, registration cycle, CPU, EXR alpha, unavailable DLSS rejection, explicit CPU fallback, orthographic")
