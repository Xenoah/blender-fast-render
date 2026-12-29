# SPDX-License-Identifier: GPL-3.0-or-later
bl_info = {
    "name": "blender-fast-render",
    "author": "blender-fast-render contributors",
    "version": (1, 0, 0),
    "blender": (4, 3, 0),
    "location": "Render Properties > Render Engine > blender-fast-render",
    "description": "Progressive CPU preview and Rust CPU, OpenGL or Vulkan ray-query rendering for Blender",
    "category": "Render",
}


def register():
    from . import engine
    engine.register()


def unregister():
    from . import engine
    engine.unregister()
