# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender render phase: --hardware or --software --out DIR. Python analysis: --report DIR."""
import argparse
import csv
from html import escape
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import time
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parent))


def gpu_uuid(value):
    if isinstance(value,(list,bytes,bytearray)):
        result = uuid.UUID(bytes=bytes(value))
    else:
        result = uuid.UUID(str(value).strip().removeprefix('GPU-'))
    if not result.int:
        raise RuntimeError('Missing physical device UUID')
    return result.hex


def pci(value):
    match = re.fullmatch(r'([0-9a-f]{4,8}):([0-9a-f]{2}):([0-9a-f]{2})(?:\.0)?',value.strip(),re.I)
    if not match:
        raise RuntimeError(f'Unrecognized PCI address {value}')
    return tuple(int(field,16) for field in match.groups())


def nvidia_devices():
    # Do not execute a same-named file in a project directory.
    if sys.platform=='win32':
        system = Path(os.environ.get('SystemRoot',r'C:\Windows'))
        programs = Path(os.environ.get('ProgramFiles',r'C:\Program Files'))
        candidates = [system/'System32/nvidia-smi.exe',programs/'NVIDIA Corporation/NVSMI/nvidia-smi.exe']
    else:
        candidates = [Path(d)/'nvidia-smi' for d in ('/usr/bin','/usr/lib/wsl/lib','/usr/local/nvidia/bin')]
    exe = next((p for p in candidates if p.is_absolute() and p.is_file()),None)
    if not exe:
        raise RuntimeError('No system NVIDIA SMI available to match the Vulkan UUID to a PCI address')
    cmd = [str(exe),'--query-gpu=uuid,pci.bus_id,name,driver_version','--format=csv,noheader']
    response = subprocess.run(cmd,check=True,capture_output=True,text=True,timeout=15)
    return list(csv.reader(response.stdout.splitlines(),skipinitialspace=True))


def optix_match(device, rows, ids):
    vendor = device['vendor']
    if isinstance(vendor,str):
        vendor = int(vendor,0)
    if vendor!=0x10de or device['software']:
        raise RuntimeError('Requires a physical NVIDIA GPU')
    key = gpu_uuid(device['uuid'])
    matches = [r for r in rows if gpu_uuid(r[0])==key]
    if len(matches)!=1:
        raise RuntimeError('Vulkan UUID did not uniquely match an NVIDIA SMI device')
    _, address, name, driver = matches[0]
    if 'RTX' not in name.upper():
        raise RuntimeError(f'NVIDIA SMI did not report an RTX device: {name}')
    address_key = pci(address)
    if sum(pci(r[1])==address_key for r in rows)!=1:
        raise RuntimeError('Ambiguous PCI device. Cannot verify an exclusive physical GPU')
    selected = []
    for device_id in ids:
        m = re.search(r'_([0-9a-f]{4,8}:[0-9a-f]{2}:[0-9a-f]{2})_OptiX$',device_id,re.I)
        if m and pci(m[1])==address_key:
            selected.append(device_id)
    if len(selected)!=1:
        raise RuntimeError(f'Expected exactly one Cycles OptiX device at {address}. Found {selected}')
    return dict(name=name,driver=driver,pci=address,uuid=key,cycles_id=selected[0])


def configure_optix(bpy,device):
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'OPTIX'
    found = prefs.get_devices_for_type('OPTIX')
    match = optix_match(device,nvidia_devices(),[d.id for d in found if d.type=='OPTIX'])
    for d in prefs.devices:
        d.use = d.type=='OPTIX' and d.id==match['cycles_id']

    def check():
        active = [(d.type,d.id) for d in prefs.devices if d.use]
        if (active != [('OPTIX',match['cycles_id'])] or prefs.compute_device_type!='OPTIX'
            or prefs.get_num_gpu_devices()!=1):
            raise RuntimeError('Cycles must have only the matched OptiX GPU enabled')
    check()
    return match,check


def preflight(bpy, vulkan, software):
    ok,message = vulkan.probe(nvidia=not software)
    if not ok:
        raise RuntimeError(f'Vulkan Ray Query unavailable: {message}')
    device = dict(vulkan.info(nvidia=not software))
    if bool(device['software'])!=software:
        raise RuntimeError('Vulkan device class differs from the requested mode')
    device['uuid'] = gpu_uuid(device['uuid'])
    if software:
        if not any(w in device['name'].lower() for w in ('llvmpipe','lavapipe')):
            raise RuntimeError('Software mode requires a Mesa software device')
        match,check = None,None
    else:
        match,check = configure_optix(bpy,device)
    return device,match,check


def import_reference(src,dest,meta):
    if src.resolve()==dest.resolve():
        raise ValueError('Choose a separate destination')
    old = json.loads((src/'timings.json').read_text(encoding='utf8'))
    for key in ('blender','max_bounces','filter','denoise','adaptive','transform','look'):
        if old[key]!=meta[key]:
            raise ValueError(f'Incompatible reference metadata: {key}')
    row, = [r for r in old['records'] if r['phase']=='reference']
    if (row['backend']!='CYCLES' or [row['width'],row['height']]!=meta['size']
        or row['seed']!=meta['seed']+1000 or row['samples']!=meta['reference_spp']):
        raise ValueError('Incompatible Cycles reference')
    for suffix in ('.png','.exr'):
        shutil.copyfile(src/('reference'+suffix),dest/('reference'+suffix))
    return dict(row,backend='CYCLES_CPU',reused=True)


def run(args):
    import bpy
    import bench
    from blender_fast_render import vulkan
    if not bpy.app.background or any(item.startswith('--cycles-device') for item in sys.argv):
        raise ValueError('Run in background mode without Cycles device overrides')
    start = time.perf_counter()
    device,match,check = preflight(bpy,vulkan,args.software)
    probe_seconds = time.perf_counter()-start
    print('VULKAN_BENCH device',device,'OptiX',match,flush=True)
    if args.probe_only:
        return
    out = args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    if (out/'vk_timings.json').exists():
        raise ValueError('Run already exists. Choose a new output directory')
    start = time.perf_counter()
    scene = bench.build_scene()
    scene.render.resolution_x,scene.render.resolution_y = args.width,args.height
    scene.render.threads = args.threads
    scene.astra.fallback = False
    scene.astra.bounces = scene.cycles.max_bounces
    scene.astra.seed = bench.SEED
    scene.astra.threads = args.threads
    build_seconds = time.perf_counter()-start
    rows = []
    counts = [2,4,8,16] if args.quality or args.hardware else []
    counts = [n for n in counts if n!=args.samples]
    meta = dict(blender=bpy.app.version_string,platform=platform.platform(),cpu=bench.cpu_model(),
                threads=args.threads, size=[args.width,args.height], device=device, optix=match,
                mode='software' if args.software else 'hardware', samples=args.samples,
                reference_spp=args.ref_samples, seed=bench.SEED, repeats=args.repeats,
                max_bounces=scene.cycles.max_bounces, filter=scene.cycles.pixel_filter_type,
                denoise=scene.cycles.use_denoising,adaptive=scene.cycles.use_adaptive_sampling,
                transform=scene.view_settings.view_transform,look=scene.view_settings.look,
                preflight_seconds=probe_seconds,scene_build_seconds=build_seconds,
                additional_spp=counts,records=rows)
    reference = import_reference(args.reference_dir,out,meta) if args.reference_dir else None

    def render(backend,phase,spp,stem):
        setup = time.perf_counter()
        seed = bench.SEED+1000 if phase=='reference' else bench.SEED
        if backend=='VULKAN':
            scene.render.engine = 'ASTRA_ULTRA'
            scene.astra.device = 'VULKAN' if args.software else 'RTX'
            scene.astra.samples = spp
            if scene.astra.fallback or scene.astra.samples!=spp:
                raise RuntimeError('Incompatible Astra settings')
        else:
            scene.render.engine = 'CYCLES'
            scene.cycles.device = 'GPU' if backend=='OPTIX' else 'CPU'
            scene.cycles.samples = spp
            scene.cycles.seed = seed
            if backend=='OPTIX':
                check()
        scene.update_tag()
        begin = time.perf_counter()
        status = bpy.ops.render.render()
        elapsed = time.perf_counter()-begin
        if status!={'FINISHED'}:
            raise RuntimeError(f'{backend} render failed: {status}')
        if backend=='OPTIX':
            check()
            if scene.cycles.device!='GPU':
                raise RuntimeError('OptiX GPU setting changed')
        elif backend=='VULKAN':
            after = vulkan.info(nvidia=args.hardware)
            if gpu_uuid(after['uuid'])!=device['uuid'] or bool(after['software'])!=args.software:
                raise RuntimeError('Vulkan adapter changed during rendering')
        png,exr = bench.write_images(scene,out,stem,True)
        row = dict(backend=backend,phase=phase,samples=spp,seed=seed,width=args.width,height=args.height,
                   setup_seconds=begin-setup,seconds=elapsed,image=png,exr=exr)
        rows.append(row)
        print('VULKAN_BENCH',json.dumps(row),flush=True)

    engines = ['VULKAN'] if args.software else ['VULKAN','OPTIX']
    for name in engines:
        render(name,'cold',args.samples,name.lower()+'_cold')
    for i in range(args.repeats):
        for name in (engines[::-1] if i%2 else engines):
            render(name,'warm',args.samples,f'{name.lower()}_{i+1}')
    for i in range(args.repeats):
        for spp in counts:
            render('VULKAN','quality',spp,f'vulkan_{spp}spp_{i+1}')
        counts = counts[1:]+counts[:1]
    if reference:
        rows.append(reference)
    else:
        render('CYCLES_CPU','reference',args.ref_samples,'reference')
    (out/'vk_timings.json').write_text(json.dumps(meta,indent=2)+'\n',encoding='utf8')


def report(out):
    import analyze

    meta = json.loads((out/'vk_timings.json').read_text(encoding='utf8'))
    machine = meta['device']
    software = meta['mode']=='software'
    n,spp = meta['repeats'],meta['samples']
    missing_match = not software and not meta['optix']
    if n<3 or missing_match or bool(machine['software'])!=software:
        raise ValueError('Unverified adapter or insufficient timings')
    if not software and gpu_uuid(machine['uuid'])!=meta['optix']['uuid']:
        raise ValueError('Vulkan and OptiX adapter identifiers differ')
    size = tuple(meta['size'])
    rows = meta['records']
    ref, = [r for r in rows if r['phase']=='reference']
    if (ref['backend']!='CYCLES_CPU' or ref['samples']!=meta['reference_spp']
        or ref['samples']<=max([spp]+meta['additional_spp']) or ref['seed']==meta['seed']):
        raise ValueError('Bad reference')
    for r in rows:
        if (r['width'],r['height'])!=size or not 0<r['seconds']<float('inf'):
            raise ValueError(f'Invalid timing or size in {r}')
        if r['phase']!='reference' and r['seed']!=meta['seed']:
            raise ValueError('Seed changed')
        for key in ('exr','image'):
            if Path(r[key]).name!=r[key]:
                raise ValueError('Invalid frame path')
    order = ['VULKAN'] if software else ['VULKAN','OPTIX']
    expected = [name for i in range(n) for name in (order[::-1] if i%2 else order)]
    if [r['backend'] for r in rows if r['phase']=='warm']!=expected:
        raise ValueError('Expected alternating warm measurements')
    target = analyze.load_exr(out/ref['exr'],size)
    analyze.load_png(out/ref['image'],size)

    def quality(row):
        analyze.load_png(out/row['image'],size)
        rgb = analyze.load_exr(out/row['exr'],size)
        if rgb.std()<=1e-5:
            raise ValueError('Empty EXR frame')
        return analyze.compare(rgb,target)

    def summarize(name,samples,phase):
        trials = [r for r in rows if r['backend']==name and r['phase']==phase and r['samples']==samples]
        if len(trials)!=n:
            raise ValueError(f'Missing trials for {name} {samples} spp')
        seconds = [r['seconds'] for r in trials]
        values = [quality(r) for r in trials]
        result = dict(backend=name,samples=samples,times_seconds=seconds,median_seconds=statistics.median(seconds),
                      linear_metrics=values,first_image=trials[0]['image'])
        for key in ('rgb_rmse','y_ssim'):
            result[key] = statistics.mean(q[key] for q in values)
        if phase=='warm':
            cold, = [r for r in rows if r['backend']==name and r['phase']=='cold']
            if cold['samples']!=samples:
                raise ValueError('Cold and warm sample counts differ')
            result.update(cold_seconds=cold['seconds'],cold_setup_seconds=cold['setup_seconds'],
                          cold_metrics=quality(cold))
        return result

    result = {k:meta[k] for k in ('device','mode','optix','blender','size','samples','repeats',
                                    'preflight_seconds','scene_build_seconds','reference_spp')}
    result['reference_reused'] = ref.get('reused',False)
    cases = [summarize('VULKAN',spp,'warm')]
    cases.extend(summarize('VULKAN',s,'quality') for s in meta['additional_spp'])
    result['vulkan'] = sorted(cases,key=lambda row:row['samples'])
    table = list(result['vulkan'])
    message = 'Mesa のソフトウェア実行です。物理 GPU の性能と OptiX は測定していません。'
    if not software:
        base = summarize('OPTIX',spp,'warm')
        table.insert(0,base)
        result['cycles_optix'] = base
        result['same_spp_optix_over_vulkan'] = base['median_seconds']/cases[0]['median_seconds']
        for c in cases:
            c['meets_target'] = c['rgb_rmse']<=base['rgb_rmse'] and c['y_ssim']>=base['y_ssim']
        eligible = [c for c in cases if c['meets_target']]
        result['quality_match'] = None
        message = '今回の Vulkan 設定では、両方の画質条件を満たす測定値がありませんでした。'
        if eligible:
            best = min(eligible,key=lambda c:c['median_seconds'])
            ratio = base['median_seconds']/best['median_seconds']
            result['quality_match'] = dict(samples=best['samples'],median_seconds=best['median_seconds'],
                                           optix_over_vulkan=ratio)
            message = (f"両方の画質条件を満たした最短の Vulkan 設定は {best['samples']} spp です。"
                       f"反復時の時間比（OptiX {spp} spp ÷ Vulkan）は {ratio:.3f} 倍でした。")
    title = 'Vulkan · Mesa software' if software else 'Vulkan RTX / Cycles OptiX'
    lines = ''
    for entry in table:
        cold = f"{entry['cold_seconds']:.4f}" if 'cold_seconds' in entry else '—'
        flag = ('達成' if entry['meets_target'] else '未達') if 'meets_target' in entry else '—'
        name = 'Cycles OptiX' if entry['backend']=='OPTIX' else 'Astra Vulkan'
        lines += (f"<tr><td>{name}</td><td>{entry['samples']}</td><td>{cold}</td>"
                  f"<td>{entry['median_seconds']:.4f}</td><td>{entry['rgb_rmse']:.6f}</td>"
                  f"<td>{entry['y_ssim']:.6f}</td><td>{flag}</td></tr>")
    cards = [(name.title(),next(r['image'] for r in rows if r['phase']=='warm' and r['backend']==name))
             for name in order]+[('Cycles CPU reference',ref['image'])]
    cards = ''.join(f'<figure><img src="{escape(file)}" alt="{text}"><figcaption>{text}</figcaption></figure>'
                    for text,file in cards)
    note = ('' if software else f' 判定条件は Cycles OptiX {spp} spp 以下の RGB RMSE と同等以上の Y SSIM です。')
    origin = '以前の測定から再利用' if result['reference_reused'] else '同じシーンから新規生成'
    html = f"""<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{title}</title><style>
body{{max-width:1100px;padding:4vw;margin:auto;font:16px/1.65 system-ui;background:#f5f2eb;color:#153d39}}
section{{display:flex;gap:12px;flex-wrap:wrap}}figure{{flex:1 1 255px;margin:0}}img{{width:100%}}
table{{width:100%;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}}
td,th{{padding:9px;text-align:right;border-bottom:1px solid #bbccc5}}td:first-child,th:first-child{{text-align:left}}
</style><h1>{title}</h1><p>{escape(machine['name'])} · Blender {escape(meta['blender'])} · {size[0]} × {size[1]} px
 · {meta['max_bounces']} バウンス · {spp} spp</p><section>{cards}</section>
<p>{message}</p><div style="overflow-x:auto"><table><thead><tr><th>方式</th><th>spp</th><th>初回（秒）</th>
<th>反復中央値（秒）</th><th>線形 RGB RMSE ↓</th><th>線形 Y SSIM ↑</th><th>判定</th></tr></thead>
<tbody>{lines}</tbody></table></div>
<p>デバイス確認 {meta['preflight_seconds']:.4f} 秒、シーン構築 {meta['scene_build_seconds']:.4f} 秒。
初回は同一 Blender プロセスでの各エンジンの初回呼び出しです。反復時は各 {n} 回測定しました。
レンダリング時間にはエンジン内のシーン変換と結果の転送を含み、画像の保存は除外しています。</p>
<p>画質基準は Cycles CPU {ref['samples']} spp（{origin}）の 32 ビット線形 EXR です。
固定シードでの反復平均を示します。SSIM は Rec.709 輝度、基準値 1、ガウス窓 11 × 11、σ = 1.5。
HDR の値をクリップせず計算するため、高輝度の外れ値は RMSE に強く影響します。{note}</p>
<a href="vk_timings.json">測定記録</a>　<a href="vk_metrics.json">評価結果</a></html>"""
    (out/'vk_report.html').write_text(html,encoding='utf8')
    (out/'vk_metrics.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    print(json.dumps(result,indent=2))


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--software',action='store_true')
    mode.add_argument('--hardware',action='store_true')
    mode.add_argument('--report',type=Path,metavar='DIR')
    parser.add_argument('--probe-only',action='store_true')
    parser.add_argument('--quality',action='store_true',help='Enable sample sweep for Mesa too')
    parser.add_argument('--out',type=Path,default=Path('vk-results'))
    parser.add_argument('--reference-dir',type=Path)
    for key,value in [('samples',8),('width',384),('height',240),('ref-samples',128),('repeats',3),('threads',4)]:
        parser.add_argument('--'+key,type=int,default=value)
    args = parser.parse_args(argv)
    if args.report:
        return report(args.report)
    if args.repeats<3 or args.threads<1 or args.samples<1:
        parser.error('Need at least three repeats, one thread and one sample')
    if args.height<48 or 5*args.width != 8*args.height:
        parser.error('Camera validation needs 16:10, at least 48 pixels high')
    if args.ref_samples<=max(args.samples,16 if args.hardware or args.quality else 0):
        parser.error('Reference must have more samples than all tested tiers')
    run(args)


if __name__=='__main__':
    main(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else sys.argv[1:])
