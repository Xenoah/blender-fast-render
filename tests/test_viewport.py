# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise an installed renderer in a real interactive Blender window.

Use a throw-away profile and --factory-startup. This creates an unsaved scene.
blender --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 \
    -P tests/test_viewport.py -- OUT
python3 tests/test_viewport.py --check OUT

Blender runs timers after --python returns. The second command checks the
result even if the UI process returned exit status zero after a timer failure.
"""
import json
from pathlib import Path
import sys
import time
import traceback

STAGES = ('red', 'green', 'zoom', 'pan', 'ortho', 'rapid', 'reopen')


def check(out):
    data = json.loads((out/'viewport.json').read_text())
    if data['status'] != 'passed' or [r['stage'] for r in data['records']] != list(STAGES):
        raise RuntimeError(data.get('failure', data['status']))
    print('PASS viewport', data['blender'], data['capture'], len(data['records']), 'states')


def dominant(rgb, index):
    return (rgb is not None and len(rgb) >= 3 and rgb[index] > .12
            and rgb[index] > 1.35*max(rgb[(index+1)%3], rgb[(index+2)%3]))


def launch(out):
    import bpy
    import gpu
    from mathutils import Quaternion
    from blender_fast_render import viewport

    if bpy.app.background:
        raise RuntimeError('This test requires the Blender UI. Omit -b.')
    if bpy.data.filepath:
        raise RuntimeError('Use --factory-startup, with no open file.')
    out.mkdir(parents=True, exist_ok=True)
    bpy.context.preferences.view.show_splash = False
    bpy.context.preferences.view.use_save_prompt = False
    win = bpy.context.window_manager.windows[0]
    area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'),
               key=lambda a: a.width*a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    space = area.spaces.active
    view = space.region_3d
    report = dict(blender=bpy.app.version_string, records=[], status='running',
                  capture='POST_PIXEL', module=viewport.__file__)
    current = {}
    handle = None

    def write():
        (out/'viewport.json').write_text(json.dumps(report, indent=2, default=str)+'\n')

    def draw():
        if bpy.context.region != region or space.shading.type != 'RENDERED':
            return
        try:
            state = dict(viewport.diagnostics())
            current['state'] = state
            if report['capture'] != 'POST_PIXEL':
                return
            x, y, w, h = gpu.state.viewport_get()
            if w <= 10 or h <= 10:
                return
            buffer = gpu.state.active_framebuffer_get()

            def sample_at(xoffset):
                buf = buffer.read_color(x+int(w*xoffset), y+h//2, 1, 1, 4, 0, 'FLOAT')
                buf.dimensions = 4
                return [round(float(buf[i]), 5) for i in range(3)]

            current['gpu'] = [sample_at(.5), sample_at(.72)]
        except Exception:
            # Some backends cannot map the active swapchain. Record the reason
            # and still require real render callbacks and changed image data.
            report['capture'] = 'screenshot'
            report['readback_error'] = traceback.format_exc()
            current.pop('gpu', None)
            print(report['readback_error'], flush=True)

    def plane(size, z, color):
        bpy.ops.mesh.primitive_plane_add(size=size, location=(0, 0, z))
        obj = bpy.context.object
        mat = bpy.data.materials.new('Viewport emission')
        mat.use_nodes = True
        tree = mat.node_tree
        tree.nodes.clear()
        node = tree.nodes.new('ShaderNodeEmission')
        node.inputs['Color'].default_value = (*color, 1.)
        output = tree.nodes.new('ShaderNodeOutputMaterial')
        tree.links.new(node.outputs['Emission'], output.inputs['Surface'])
        obj.data.materials.append(mat)
        return node.inputs['Color']

    def screenshot(stage, sample=False):
        path = out/(stage+'.png')
        # Xvfb/llvmpipe may not expose the swapchain to screenshot_area.
        # Opt in only inside the isolated, single-window Xvfb test session.
        if '--xvfb-capture' in sys.argv:
            import subprocess
            crop = f'{area.width}x{area.height}+{area.x}+{win.height-area.height-area.y}'
            subprocess.run(['import', '-window', 'root', '-crop', crop, str(path)], check=True)
            report['capture'] = 'Xvfb'
        elif bpy.ops.screen.screenshot_area(filepath=str(path), check_existing=False) != {'FINISHED'}:
            raise RuntimeError('Blender failed to capture the viewport')
        if sample:
            img = bpy.data.images.load(str(path), check_existing=False)
            try:
                w, h = img.size
                samples = []
                for fraction in (.5, .72):
                    i = ((h//2)*w+int(w*fraction))*4
                    samples.append(list(img.pixels[i:i+3]))
                return samples
            finally:
                bpy.data.images.remove(img)

    def wait_for(stage, center, side=None):
        def matches(screen):
            return bool(screen and dominant(screen[0], center)
                        and (side is None or dominant(screen[1], side)))

        start = time.monotonic()
        last_capture = 0.
        current.clear()
        area.tag_redraw()
        while True:
            yield .05
            st = current.get('state', {})
            elapsed = time.monotonic()-start
            screen = current.get('gpu')
            if elapsed > 35 or st.get('error'):
                raise RuntimeError(f'{stage} failed after {elapsed:.2f}s, last draw {current}')
            if not (st.get('frames') and st.get('draws') and dominant(st.get('last_rgb'), center)):
                continue
            if stage not in ('red', 'reopen') and report['records'][-1]['serial'] == st.get('serial'):
                continue
            if report['capture'] in {'screenshot','Xvfb'} or not matches(screen):
                # In some Blender GPU backends POST_PIXEL is bound to a
                # transparent overlay instead of the combined viewport.
                if elapsed < .6 or time.monotonic()-last_capture < .6:
                    continue
                last_capture = time.monotonic()
                report['capture'] = 'screenshot'
                screen = screenshot(stage, sample=True)
                current['screenshot'] = screen
                if not matches(screen):
                    continue
            rec = {k: st.get(k) for k in
                   ('serial', 'frames', 'draws', 'samples', 'size', 'last_rgb', 'device')}
            rec.update(stage=stage, screen=screen, seconds=elapsed)
            expected = max(0., min(1., rec['last_rgb'][center]))
            srgb = 1.055*expected**(1./2.4)-.055
            if report['capture']=='Xvfb' and (abs(screen[0][center]-srgb) > .05
                    or max(screen[0][(center+1)%3],screen[0][(center+2)%3]) > .18):
                raise RuntimeError(f'Unexpected display transfer on {stage}: {screen[0]}')
            report['records'].append(rec)
            print('VIEWPORT', rec, flush=True)
            if report['capture'] == 'POST_PIXEL' and stage in ('red', 'green', 'zoom', 'pan'):
                try:
                    screenshot(stage)
                except Exception:
                    report['screenshot_error'] = traceback.format_exc()
            write()
            return

    def run():
        nonlocal handle
        s = bpy.context.scene
        s.render.engine = 'ASTRA_ULTRA'
        s.astra.device = 'CPU'
        s.astra.threads = 2
        s.astra.bounces = 0
        s.astra.samples = 4
        s.view_settings.view_transform = 'Standard'
        bpy.ops.object.select_all(action='SELECT')
        bpy.ops.object.delete(use_global=False)
        s.camera = None  # Free view must work without a camera.
        plane(100., -1., (.01, .01, .85))
        tint = plane(2.2, 0., (.9, .01, .01))
        space.overlay.show_overlays = False
        space.show_gizmo = False
        space.lens = 50
        view.view_rotation = Quaternion((1., 0., 0., 0.))
        view.view_distance = 14.
        view.view_location = (0., 0., 0.)
        view.view_perspective = 'PERSP'
        handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), 'WINDOW', 'POST_PIXEL')
        space.shading.type = 'RENDERED'
        yield from wait_for('red', 0, 2)
        tint.default_value = (.01, .85, .01, 1.)
        yield from wait_for('green', 1, 2)
        view.view_distance = 2.2
        yield from wait_for('zoom', 1, 1)
        view.view_location = (4., 0., 0.)
        yield from wait_for('pan', 2)
        view.view_perspective = 'ORTHO'
        view.view_location = (0., 0., 0.)
        yield from wait_for('ortho', 1)
        for i in range(6):
            view.view_location = ((i%2)*4., 0., 0.)
            view.view_rotation = Quaternion((0, 1, 0), i*.05)
            area.tag_redraw()
            yield .018
        view.view_perspective = 'PERSP'
        view.view_location = (0., 0., 0.)
        tint.default_value = (.88, .01, .01, 1.)
        yield from wait_for('rapid', 0)
        space.shading.type = 'SOLID'
        yield .35
        tint.default_value = (.01, .86, .01, 1.)
        space.shading.type = 'RENDERED'
        yield from wait_for('reopen', 1)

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
        print('VIEWPORT RESULT', report['status'], report['capture'], flush=True)
        if handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
        space.shading.type = 'SOLID'
        bpy.app.timers.register(quit_ui, first_interval=.55)

    write()
    bpy.app.timers.register(step, first_interval=.45)


if __name__ == '__main__':
    if '--check' in sys.argv:
        check(Path(sys.argv[sys.argv.index('--check')+1]))
    else:
        launch(Path(sys.argv[sys.argv.index('--')+1]).resolve())
