# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a live camera view in a disposable Blender UI session. Never saves the scene.

blender --factory-startup --disable-autoexec --addons blender_fast_render \
    Hitsuji-No-Otoshimono.blend --python-exit-code 1 -P tests/test_hitsuji_view.py -- OUT
python3 tests/test_hitsuji_view.py --check OUT
"""
import json
from math import sqrt
from pathlib import Path
import sys
import time
import traceback


def check(out):
    data = json.loads((out/'hitsuji-view.json').read_text())
    if data['status'] != 'passed' or len(data['records']) != 2:
        raise RuntimeError(data.get('failure', data['status']))
    for rec in data['records']:
        assert (out/rec['image']).is_file()
        print('PASS', rec['image'], rec['size'], rec['samples'], 'spp',
              round(rec['first_seconds'], 3), 's first,', round(rec['seconds'], 3),
              's complete,', round(rec['colorful_pct'], 2), '% colorful')


def launch(out):
    import bpy
    import numpy as np
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from blender_fast_render import viewport, bl_info

    if bpy.app.background or not bpy.data.filepath:
        raise RuntimeError('Run in the Blender UI with the Hitsuji scene loaded')
    out.mkdir(exist_ok=True, parents=True)
    bpy.context.preferences.view.show_splash = False
    bpy.context.preferences.view.use_save_prompt = False
    win = bpy.context.window_manager.windows[0]
    area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'),
               key=lambda a: a.width*a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space = area.spaces.active
    view = space.region_3d
    scene = win.scene
    records = []
    report = dict(blender=bpy.app.version_string, version=bl_info['version'],
                  records=records, status='running', capture='screenshot_area',
                  frame=174, scene=scene.name, width=640, spp=4, bounces=3)

    def write():
        (out/'hitsuji-view.json').write_text(json.dumps(
            report, indent=2, ensure_ascii=False, default=str)+'\n', encoding='utf-8')

    def bounds():
        # Project the actual camera corners into the window region, without
        # assuming how much space toolbars, the header or the timeline use.
        camera = scene.camera
        transform = camera.matrix_world.normalized()
        corners = [location_3d_to_region_2d(region, view, transform @ p)
                   for p in camera.data.view_frame(scene=scene)]
        xs, ys = zip(*corners)
        return min(xs), min(ys), max(xs), max(ys)

    def scale(factor):
        zoom = sqrt(2.) + view.view_camera_zoom / 50.
        view.view_camera_zoom = (sqrt(factor)*zoom - sqrt(2.))*50.
        area.tag_redraw()

    def render_view(filename):
        prev = records[-1]['serial'] if records else None
        start = time.perf_counter()
        first = None
        area.tag_redraw()
        while True:
            yield .025
            st = dict(viewport.diagnostics())
            elapsed = time.perf_counter()-start
            if st.get('error') or elapsed > 75:
                raise RuntimeError(f'{filename} failed after {elapsed:.2f}s, {st}')
            if (not st.get('draws') or not st.get('frames') or st.get('serial') == prev
                    or not st.get('samples')):
                continue
            if first is None:
                first = elapsed
            if st['samples'] >= 4 and max(st['size']) == 640:
                break
        assert st['device'] == 'CPU' and view.view_perspective == 'CAMERA'
        # Leave time to swap the display buffer before taking the screenshot.
        yield .15
        path = out/filename
        # Xvfb/llvmpipe may not expose the swapchain to screenshot_area.
        # Opt in only inside the isolated, single-window Xvfb test session.
        if '--xvfb-capture' in sys.argv:
            import subprocess
            crop = f'{area.width}x{area.height}+{area.x}+{win.height-area.height-area.y}'
            subprocess.run(['import', '-window', 'root', '-crop', crop, str(path)], check=True)
            report['capture'] = 'Xvfb'
        elif bpy.ops.screen.screenshot_area(filepath=str(path), check_existing=False) != {'FINISHED'}:
            raise RuntimeError('Blender failed to capture the viewport')
        x0, y0, x1, y1 = bounds()
        if x0 < 0 or y0 < 0 or x1 > region.width or y1 > region.height:
            raise RuntimeError(f'Camera frame clipped: {bounds()}')
        box = [round(x0+region.x-area.x), round(y0+region.y-area.y),
               round(x1+region.x-area.x), round(y1+region.y-area.y)]
        rec = {k: st.get(k) for k in
               ('serial', 'frames', 'draws', 'samples', 'size', 'last_rgb', 'device', 'uploads')}
        rec.update(image=filename, first_seconds=first, seconds=elapsed,
                   camera_box=box, zoom=view.view_camera_zoom)
        records.append(rec)
        print('HITSUJI VIEW', rec, flush=True)
        write()

    def pixels(rec):
        image = bpy.data.images.load(str(out/rec['image']), check_existing=False)
        try:
            w, h = image.size
            buf = np.empty(w*h*4, np.float32)
            image.pixels.foreach_get(buf)
            rgb = buf.reshape(h, w, 4)[:, :, :3]
            x0, y0, x1, y1 = rec['camera_box']
            crop = rgb[y0+4:y1-4, x0+4:x1-4]
            assert crop.size and np.isfinite(crop).all()
            rec['colorful_pct'] = float((np.ptp(crop, axis=2) > .08).mean()*100)
            rec['mean_rgb'] = crop.mean(axis=(0, 1), dtype=np.float64).tolist()
            if rec['colorful_pct'] < 20:
                raise RuntimeError(f'Insufficient color in camera frame: {rec}')
            return rgb
        finally:
            bpy.data.images.remove(image)

    def run():
        space.shading.type = 'SOLID'
        scene.frame_set(174)
        assert scene.camera and (scene.render.resolution_x, scene.render.resolution_y) == (960, 720)
        scene.render.engine = 'ASTRA_ULTRA'
        a = scene.astra
        a.device, a.color_source, a.threads = 'CPU', 'MATERIAL', 4
        a.preview_width, a.preview_samples, a.preview_bounces = 640, 4, 3
        space.overlay.show_overlays = False
        space.show_gizmo = space.show_region_ui = space.show_region_toolbar = False
        space.lock_camera = False
        space.camera = scene.camera
        view.view_perspective = 'CAMERA'
        view.view_camera_offset = (0., 0.)
        view.view_camera_zoom = 0
        area.tag_redraw()
        yield .4
        x0, y0, x1, y1 = bounds()
        scale(.91 * min(region.width/(x1-x0), region.height/(y1-y0)))
        yield .2
        assert bpy.ops.astra.live_preview() == {'FINISHED'}
        assert space.shading.type == 'RENDERED'
        yield from render_view('hitsuji.png')
        scale(.76)
        yield from render_view('hitsuji-zoom.png')
        space.shading.type = 'SOLID'
        assert records[0]['uploads']==records[1]['uploads'], records
        first, second = map(pixels, records)
        x0, y0, x1, y1 = records[1]['camera_box']
        diff = np.abs(first[y0+4:y1-4, x0+4:x1-4]-second[y0+4:y1-4, x0+4:x1-4])
        report['zoom_mae'] = float(diff.mean())
        old = records[0]['camera_box']
        if x1-x0 >= .85*(old[2]-old[0]) or report['zoom_mae'] < .015:
            raise RuntimeError('Zoom did not change the displayed image')

    workflow = run()

    def quit_ui():
        bpy.ops.wm.quit_blender()

    def step():
        try:
            with bpy.context.temp_override(window=win, area=area, region=region):
                return next(workflow)
        except StopIteration:
            report['status'] = 'passed'
        except Exception:
            report['status'] = 'failed'
            report['failure'] = traceback.format_exc()
            print(report['failure'], flush=True)
        write()
        print('HITSUJI VIEW RESULT', report['status'], flush=True)
        space.shading.type = 'SOLID'
        bpy.app.timers.register(quit_ui, first_interval=.55)

    write()
    bpy.app.timers.register(step, first_interval=.6)


if __name__ == '__main__':
    if '--check' in sys.argv:
        check(Path(sys.argv[sys.argv.index('--check')+1]))
    else:
        launch(Path(sys.argv[sys.argv.index('--')+1]).resolve())
