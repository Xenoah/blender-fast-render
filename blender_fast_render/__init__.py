# SPDX-License-Identifier: GPL-3.0-or-later
bl_info = {
    "name": "blender-fast-render",
    "author": "blender-fast-render contributors",
    "version": (6, 3, 3),
    "blender": (4, 3, 0),
    "location": "Render Properties > Render Engine > blender-fast-render",
    "description": "Rust CPU, OpenGL and Vulkan KHR ray-query path tracing for final frames",
    "category": "Render",
}


def register():
    from . import engine
    engine.register()


def unregister():
    from . import engine
    engine.unregister()
