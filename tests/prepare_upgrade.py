# SPDX-License-Identifier: GPL-3.0-or-later
"""Use a disposable Blender profile only. Install 6.3.4, disable it, close
Blender and run install.py on 1.0.0 in the same profile in a new process.
The two versions' edited Python modules must remain distinguishable to
timestamp-based bytecode caches even for installations within one second.
"""
import bpy
import os
import sys
import zipfile
from pathlib import Path

old, new = (Path(x).resolve() for x in sys.argv[sys.argv.index('--')+1:])
scripts = Path(os.environ['BLENDER_USER_SCRIPTS']).resolve()
assert not (scripts/'addons'/'blender_fast_render').exists(), 'Use a fresh profile'
with zipfile.ZipFile(old) as previous, zipfile.ZipFile(new) as release:
    for f in previous.namelist():
        if f.endswith('.py') and f in release.namelist():
            src = previous.read(f)
            dst = release.read(f)
            assert src == dst or len(src) != len(dst), f'Stale bytecode risk for {f}'
ops = bpy.ops.preferences
assert ops.addon_install(filepath=str(old), overwrite=True) == {'FINISHED'}
assert ops.addon_enable(module='blender_fast_render') == {'FINISHED'}
import blender_fast_render
from blender_fast_render import cpu
assert blender_fast_render.bl_info['version'] == (6, 3, 4)
assert cpu.library().astra_version() == 0x06030401
assert ops.addon_disable(module='blender_fast_render') == {'FINISHED'}
assert bpy.ops.wm.save_userpref() == {'FINISHED'}
print('PASS 6.3.4 loaded and disabled, Python module sizes checked')
