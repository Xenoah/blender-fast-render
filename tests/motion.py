# SPDX-License-Identifier: GPL-3.0-or-later
"""Sequence test with optional --vulkan and --reference flags after the output directory. Run from the source root with the add-on installed.

blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 \
    -P tests/motion.py -- ./motion
"""
import json
from pathlib import Path
import runpy
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
import numpy as np


bench = runpy.run_path(str(Path(__file__).with_name("bench.py")))
box, surface, link = (bench[k] for k in ("box", "surface", "link"))
W, H, SPP, BOUNCES, SEED = 160, 100, 16, 5, 42
POSES = [(-1.12, -0.12, 0.66), (-0.54, -0.35, 0.66), (-0.74, 0.22, 0.66)]
ENGINES = {"astra": "ASTRA_ULTRA", "cycles": "CYCLES"}


def sphere(name, location, radius, material):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, radius=radius,
                                         location=location)
    obj = bpy.context.object
    obj.name = name
    obj.data.materials.append(material)
    for face in obj.data.polygons:
        face.use_smooth = True
    return obj


def aim(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def scene_setup():
    scene = bpy.context.scene
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene.timeline_markers.clear()
    scene.frame_start, scene.frame_end = 1, 3
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.12, 0.14, 0.16, 1)
    scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.65
    box("Limestone", (0, 0, -0.05), (12, 12, 0.1), surface("Chalk", (0.72, 0.66, 0.56)))
    box("Bounce wall", (0, 2.45, 2.6), (12, 0.1, 5.2), surface("Marine", (0.035, 0.13, 0.22)))
    box("Bounce card", (-3.2, 0, 1.5), (0.1, 4.8, 3), surface("Mint", (0.26, 0.63, 0.57)))
    for i in range(5):
        box("Reed", (0.5*i - 1.05, 2.35, 1.4), (0.08, 0.08, 2.8),
            surface("Porcelain", (0.65, 0.74, 0.72)), radius=0.025)

    glass = bpy.data.materials.new("Aqua glass")
    glass.use_nodes = True
    tree = glass.node_tree
    glass_node = tree.nodes.new("ShaderNodeBsdfGlass")
    glass_node.inputs["IOR"].default_value = 1.46
    glass_node.inputs["Color"].default_value = (0.4, 0.93, 0.98, 1)
    glass_node.inputs["Roughness"].default_value = 0.0
    tree.links.new(glass_node.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    moving = sphere("Moving glass", POSES[0], 0.66, glass)
    for frame, xyz in enumerate(POSES, 1):
        moving.location = xyz
        moving.keyframe_insert(data_path="location", frame=frame)
    metal = sphere("Polished bronze", (0.86, 0.32, 0.775), 0.775,
                   surface("Bronze", (0.93, 0.41, 0.125), metal=1.0, rough=0.17))

    for name, pos, energy, width, height in (
        ("Window", (-1.7, -2.5, 4.2), 340, 2.6, 1.9),
        ("Strip", (2.2, 1.5, 2.6), 145, 0.55, 2.2),
    ):
        light = bpy.data.lights.new(name, "AREA")
        light.shape, light.energy = "RECTANGLE", energy
        light.size, light.size_y = width, height
        aim(link(name, light, pos), (0, 0, 0.46))

    for frame, name, pos in ((1, "A", (0, -6.2, 2.3)), (3, "B", (-3.6, -4.6, 3.8))):
        camera = link(name, bpy.data.cameras.new(name), pos)
        camera.data.lens = 53
        aim(camera, (0, 0.15, 0.8))
        scene.timeline_markers.new(name, frame=frame).camera = camera
        if frame == 1:
            scene.camera = camera

    r = scene.render
    r.engine = "CYCLES"
    r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, 100
    r.threads_mode, r.threads = "FIXED", 4
    r.film_transparent, r.dither_intensity = False, 0.0
    r.image_settings.file_format, r.image_settings.color_mode = "PNG", "RGB"
    r.image_settings.color_depth = "8"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    c, a = scene.cycles, scene.astra
    a.device = c.device = "CPU"
    a.threads, a.fallback = 4, False
    c.use_denoising = c.use_adaptive_sampling = c.use_animated_seed = False
    c.pixel_filter_type, c.filter_width, c.blur_glossy = "BOX", 1.0, 0
    a.samples = c.samples = SPP
    a.seed = c.seed = SEED
    a.bounces = c.max_bounces = BOUNCES
    c.diffuse_bounces = c.glossy_bounces = c.transmission_bounces = BOUNCES
    return scene, moving, metal


def read_image(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        assert tuple(image.size) == (W, H), path
        assert image.is_float == (path.suffix == ".exr"), path
        # Read display codes for PNG, scene-linear values for float EXR.
        if not image.is_float:
            image.colorspace_settings.name = "Non-Color"
        pixels = np.empty((H, W, 4), dtype=np.float32)
        image.pixels.foreach_get(pixels.ravel())
        assert np.isfinite(pixels).all() and (pixels[:, :, 3] == 1).all(), path
        rgb = pixels[:, :, :3]
        assert rgb.min() >= -1.e-6 and 0.02 < rgb.std() and rgb.max() < 1.e4, path
        assert (rgb.mean(axis=(1, 2)) > 0.001).all(), f"Empty scanline in {path}"
        assert (rgb.mean(axis=(0, 2)) > 0.001).all(), f"Empty column in {path}"
        return rgb
    finally:
        bpy.data.images.remove(image)


def roi(scene, rgb, point):
    """Central 9 x 9 crop of a feature in bottom-up Blender image coordinates."""
    p = world_to_camera_view(scene, scene.camera, Vector(point))
    x, y = int(W * p.x), int(H * p.y)
    assert 4 <= x < W - 4 and 4 <= y < H - 4
    return rgb[y-4:y+5, x-4:x+5].mean(axis=(0, 1))


def count_spikes(exr):
    """Heuristic only. Small highlights and sampled caustics can trigger this too."""
    lum = exr @ np.array([0.2126, 0.7152, 0.0722])
    median = np.median(np.lib.stride_tricks.sliding_window_view(lum, (3, 3)), axis=(2, 3))
    center = lum[1:-1, 1:-1]
    return int(np.count_nonzero((center > 1.0) & (center > 5.0 * median)))


def run(out, device="CPU", reference=False):
    if not __debug__:
        raise RuntimeError("This test requires Python assertions")
    out.mkdir(parents=True, exist_ok=True)
    (out / "motion.json").write_text('{"passed":false}\n', encoding="utf-8")
    scene, glass, metal = scene_setup()
    scene.astra.device = device
    report = dict(blender=bpy.app.version_string, device=device, cycles_device="CPU", threads=4, size=[W, H],
                  spp=SPP, bounces=BOUNCES, seed=SEED, camera=["A", "A", "B"],
                  glass_positions=POSES, color="AgX Medium High Contrast PNG / linear RGB float32 EXR",
                  spike_rule="Interior linear Y > 1 and > 5x local 3x3 median. Includes highlights.",
                  roi="9x9 pixels around projected centers, floor at (0, -0.55, 0)")
    images = {}

    def render(frame, stem):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        assert scene.camera.name == report["camera"][frame-1], "Camera marker failed"
        assert np.allclose(glass.location, POSES[frame-1]), "Incorrect animated transform"
        status = bpy.ops.render.render()
        assert "FINISHED" in status, (stem, status)
        png, exr = bench["write_images"](scene, out, stem, True)
        return read_image(out / png), read_image(out / exr)

    for name, engine in ENGINES.items():
        scene.render.engine = engine
        frames = []
        for frame in range(1, 4):
            png, exr = render(frame, f"{name}_{frame:02}")
            images[name, frame] = png, exr
            cool = roi(scene, exr, glass.location)
            warm = roi(scene, exr, metal.location)
            assert cool[1] > 1.2 * cool[0], (name, frame, "glass", cool)
            assert warm[0] > 1.2 * warm[2], (name, frame, "bronze", warm)
            frames.append(dict(frame=frame, peak_linear=float(exr.max()),
                               bright_spikes=count_spikes(exr),
                               glass_rgb=cool.tolist(), metal_rgb=warm.tolist()))
        deltas = [float(np.abs(images[name, i][0] - images[name, i+1][0]).mean())
                  for i in (1, 2)]
        assert min(deltas) > 0.005, (name, "Stale frame", deltas)
        report[name] = dict(frames=frames, consecutive_png_mae=deltas)

        if name == "astra":
            repeat = render(1, "astra_01_after_cut")
            assert all(np.array_equal(a, b) for a, b in zip(repeat, images[name, 1])), "Stale state"
            report["astra"]["repeat_png_exr_pixels_identical"] = True
            # Isolate indirect paths using the same scene, seed, camera and first-hit samples.
            scene.astra.bounces = 0
            _, direct = render(1, "astra_01_direct")
            scene.astra.bounces = BOUNCES
            full = images[name, 1][1]
            for label, point in (("floor", (0, -0.55, 0)), ("metal", metal.location),
                                 ("glass", glass.location)):
                value = float(roi(scene, full, point).mean())
                control = float(roi(scene, direct, point).mean())
                assert value > control + 0.005, (label, value, control)
                report["astra"][label + "_mean_rgb_linear"] = dict(full=value, zero_bounces=control)
    report["pairwise_linear_rmse_16spp"] = [
        float(np.sqrt(np.mean((images["astra", i][1] - images["cycles", i][1])**2)))
        for i in range(1, 4)]
    report["pairwise_png_mae_16spp"] = [
        float(np.abs(images["astra", i][0] - images["cycles", i][0]).mean())
        for i in range(1, 4)]
    if reference:
        scene.render.engine = "CYCLES"
        scene.cycles.samples, scene.cycles.seed = 128, SEED+1000
        report["reference"] = dict(samples=128, seed=SEED+1000, device="CYCLES CPU")
        for frame in range(1, 4):
            _, target = render(frame, f"reference_{frame:02}")
            for name in ENGINES:
                rgb = images[name, frame][1].astype(np.float64)
                rmse = float(np.sqrt(np.mean((rgb-target)**2)))
                report[name]["frames"][frame-1]["linear_rmse_vs_reference"] = rmse
    report["passed"] = True
    (out / "motion.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n",
                                     encoding="utf-8")
    print("Motion and cut tests passed", out)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--")+1:]
    run(Path(args[0]).resolve(), "VULKAN" if "--vulkan" in args else "CPU",
        "--reference" in args)
