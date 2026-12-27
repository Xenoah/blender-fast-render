# SPDX-License-Identifier: GPL-3.0-or-later
bl_info = {
    "name": "Astra6.3 Ultra",
    "author": "Astra Engine",
    "version": (6, 3, 2),
    "blender": (4, 3, 0),
    "location": "Render Properties > Render Engine > Astra6.3 Ultra",
    "description": "Rust CPU, OpenGL and Vulkan KHR ray-query path tracing for final frames",
    "category": "Render",
}


def register():
    from . import engine
    engine.register()


def unregister():
    from . import engine
    engine.unregister()
