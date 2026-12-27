# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure bench.py output. Requires NumPy, Pillow, SciPy and OpenEXR >= 3.3."""

import argparse
from base64 import b64encode
from html import escape
import json
import math
from pathlib import Path
import statistics

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter


def camera_test(rgb):
    """Loose composition checks for this particular scene, independent of renderer."""
    h,w,_ = rgb.shape

    def region(x0,y0,x1,y1):
        return rgb[int(h*y0):int(h*y1),int(w*x0):int(w*x1)].mean((0,1))

    if min(w,h) < 48 or abs(w/h-1.6) > .01:
        raise ValueError('The camera composition checks require a 16:10 frame of at least 48 px high')
    top = region(.4,.20,.48,.28)
    lens = region(.4,.57,.45,.72)
    paint = region(.60,.46,.68,.7)
    if not (.09 < rgb.mean() < .94 and rgb.std() > .08):
        raise ValueError('Blank frame or exposure outside expected range')
    if top.mean()-lens.mean() < .2:
        raise ValueError('Bright top and dark lens not in expected positions. Check image orientation')
    if paint[1] < paint[0]+.05:
        raise ValueError('Teal body missing. Check material export and channel order')


def load_png(path, size):
    with Image.open(path) as image:
        if image.size != size or image.format != 'PNG':
            raise ValueError(f'Expected {size} PNG, got {image.size} {image.format}')
        if 'A' in image.getbands() and image.getchannel('A').getextrema() != (255,255):
            raise ValueError('Unexpected transparency')
        rgb = np.asarray(image.convert('RGB'), dtype=np.float64)/255
    try:
        camera_test(rgb)
    except ValueError as err:
        raise ValueError(f'{path.name}: {err}') from err
    return rgb


def compare(rgb, ref):
    """Unit-peak RGB PSNR and Y SSIM (11x11, sigma 1.5). Never clamp HDR values."""
    mse = float(np.mean((rgb-ref)**2))
    luma = np.array([.2126,.7152,.0722])
    x, y = rgb@luma, ref@luma

    def smooth(v):
        return gaussian_filter(v, sigma=1.5, truncate=3.5)

    a, b = smooth(x), smooth(y)
    vx, vy = smooth(x*x)-a*a, smooth(y*y)-b*b
    cov = smooth(x*y)-a*b
    c1,c2 = .01**2,.03**2
    local = ((2*a*b+c1)*(2*cov+c2))/((a*a+b*b+c1)*(vx+vy+c2))
    return {
        'rgb_rmse':math.sqrt(mse),
        'rgb_psnr_db':-10*math.log10(mse) if mse > 0 else None,
        'y_ssim':float(local[5:-5,5:-5].mean()),
    }


def load_exr(path, size):
    import OpenEXR
    with OpenEXR.File(str(path)) as exr:
        rgb = exr.channels()['RGB'].pixels
        if rgb.dtype != np.float32 or rgb.shape != (size[1],size[0],3):
            raise ValueError(f'{path.name} requires a float32 RGB buffer at {size}')
        if not np.isfinite(rgb).all():
            raise ValueError(f'{path.name} contains non-finite values')
        return rgb.astype(np.float64)


def analyze(path):
    meta = json.loads((path/'timings.json').read_text(encoding='utf8'))
    rows = meta['records']
    ref_row, = [r for r in rows if r['phase']=='reference']
    if ref_row['backend']!='CYCLES':
        raise ValueError('Expected Cycles reference')
    size = ref_row['width'], ref_row['height']
    ref = load_png(path/ref_row['image'],size)
    ref_linear = load_exr(path/ref_row['exr'],size)
    samples = {r['samples'] for r in rows if r['phase']=='warm'}
    if len(samples) != 1:
        raise ValueError('Samples must match for both baseline measurements')
    spp, = samples
    if ref_row['samples'] <= spp or ref_row['seed']==meta['seed']:
        raise ValueError('Reference must use a higher sample count and an independent seed')
    result = dict(size=size, samples=spp, reference_samples=ref_row['samples'],
                  reference_seconds=ref_row['seconds'], reference_seed=ref_row['seed'],
                  reference_max_linear_rgb=float(ref_linear.max()),
                  scene_build_seconds=meta['scene_build_seconds'])
    frames = {}

    def measure(trials):
        if not trials:
            raise ValueError('Missing render trials')
        seconds = [r['seconds'] for r in trials]
        images = [load_png(path/r['image'],size) for r in trials]
        linear = [load_exr(path/r['exr'],size) for r in trials]
        qualities = [compare(img,ref_linear) for img in linear]
        summary = {
            'samples':trials[0]['samples'],
            'seconds':seconds, 'median_seconds':statistics.median(seconds),
            'max_repeat_delta_8bit':int(round(max(np.max(abs(img-images[0])) for img in images)*255)),
            'max_repeat_delta_linear':float(max(np.max(abs(img-linear[0])) for img in linear)),
            'quality_vs_reference':[compare(img,ref) for img in images],
            'linear_quality_vs_reference':qualities,
            'linear_mean':{key:statistics.mean(q[key] for q in qualities)
                           for key in ('rgb_rmse','y_ssim')},
        }
        return summary,images[0],linear[0]

    for name in ('CPU','CYCLES'):
        trials = [r for r in rows if r['backend']==name and r['phase']=='warm']
        cold, = [r for r in rows if r['backend']==name and r['phase']=='cold']
        result[name], png, exr = measure(trials)
        frames[name] = png,exr
        result[name]['cold_setup_seconds'] = cold['setup_seconds']
        result[name]['cold_seconds'] = cold['seconds']
        load_png(path/cold['image'],size)
        cold_img = load_exr(path/cold['exr'],size)
        result[name]['cold_vs_first_max_delta_linear'] = float(np.max(abs(cold_img-exr)))

    astra,cycles = result['CPU'],result['CYCLES']
    result['cycles_over_astra_median'] = cycles['median_seconds']/astra['median_seconds']
    result['astra_vs_cycles_first'] = compare(frames['CPU'][0], frames['CYCLES'][0])
    result['linear_astra_vs_cycles_first'] = compare(frames['CPU'][1], frames['CYCLES'][1])
    extra = [r for r in rows if r['phase']=='quality' and r['backend']=='CPU']
    counts = sorted({r['samples'] for r in extra})
    if meta['quality_sweep'] and set(counts)!={2,4,8,16}-{spp}:
        raise ValueError('Incomplete quality sweep')
    candidates = [astra]+[measure([r for r in extra if r['samples']==s])[0] for s in counts]
    if any(len(c['seconds']) != len(cycles['seconds']) for c in candidates):
        raise ValueError('Unequal trial counts')
    target = cycles['linear_mean']
    for c in candidates:
        measured = c['linear_mean']
        c['meets_target'] = (measured['rgb_rmse'] <= target['rgb_rmse']
                             and measured['y_ssim'] >= target['y_ssim'])
    eligible = [c for c in candidates if c['meets_target']]
    result['quality_sweep'] = sorted(candidates,key=lambda c:c['samples'])
    result['quality_match'] = None
    if eligible:
        fastest = min(eligible,key=lambda c:c['median_seconds'])
        result['quality_match'] = dict(samples=fastest['samples'],
            median_seconds=fastest['median_seconds'], linear_mean=fastest['linear_mean'],
            cycles_over_astra_median=cycles['median_seconds']/fastest['median_seconds'])
    (path/'metrics.json').write_text(json.dumps(result,indent=2)+'\n', encoding='utf8')
    write_html(path,meta,result)
    return result


def write_html(path,meta,data):
    def image(file):
        return 'data:image/png;base64,'+b64encode((path/file).read_bytes()).decode('ascii')

    def metric(row):
        q = row['quality_vs_reference'][0]
        psnr = f"{q['rgb_psnr_db']:.2f}" if q['rgb_psnr_db'] is not None else '∞'
        return f"{psnr} dB &nbsp; / &nbsp; {q['y_ssim']:.4f}"

    def times(row):
        return ' · '.join(f'{s:.3f}' for s in row['seconds'])

    cpu,cycles=data['CPU'],data['CYCLES']
    size=' × '.join(map(str,data['size']))
    spp,ref=data['samples'],data['reference_samples']
    def table_row(label,row,status):
        value = row['linear_mean']
        return (f"<tr><td>{label}</td><td>{row['samples']}</td>"
                f"<td>{row['median_seconds']:.3f}</td><td>{value['rgb_rmse']:.5f}</td>"
                f"<td>{value['y_ssim']:.5f}</td><td>{status}</td></tr>")

    rows = table_row('Cycles',cycles,'基準')
    for candidate in data['quality_sweep']:
        rows += table_row('Astra',candidate,'達成' if candidate['meets_target'] else '未達')
    best = data['quality_match']
    if best:
        conclusion = (f"両方の条件を満たした最短の測定値は Astra {best['samples']} spp の"
                      f" {best['median_seconds']:.3f} 秒です。Cycles {spp} spp の時間をこの値で割ると"
                      f" {best['cycles_over_astra_median']:.2f} 倍です。")
    else:
        conclusion = '今回測定した Astra の設定には、両方の条件を満たすものがありませんでした。'
    html=f"""<!doctype html>
<html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Astra6.3 Ultra | CPU レンダリング比較</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#f3f1ec;color:#172a29;font:16px/1.65 system-ui,sans-serif}}
main{{max-width:1250px;margin:auto;padding:4vw 3vw}}
h1,h2,p,figure{{margin:0}} h1{{font-size:clamp(26px,4vw,44px);letter-spacing:-.03em;margin:6px 0 14px}}
h2{{font-size:20px}} small{{font-size:14px;color:#4c6261}} .tag{{letter-spacing:.16em;font-size:13px;font-weight:700;color:#14655a}}
table{{width:100%;font-variant-numeric:tabular-nums;border-collapse:collapse;white-space:nowrap}}
td,th{{text-align:right;border-bottom:1px solid #b4c3be;padding:7px 10px}}th:first-child,td:first-child{{text-align:left}}
article{{margin-top:24px}}
section{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:30px 0}}
figure{{background:white;border-radius:12px;overflow:hidden}}img{{width:100%;display:block}}figcaption{{padding:14px 18px}}
strong{{font-size:27px;display:block;color:#106c62;letter-spacing:-.02em}}
p{{max-width:90ch;margin:10px 0}}article{{border-top:1px solid #b4c3be;padding-top:20px}}
@media(max-width:760px){{section{{grid-template-columns:1fr}}}}
</style>
<main><header class="tag">ASTRA6.3 ULTRA &nbsp; / &nbsp; CPU BENCHMARK</header>
<h1>スタジオカメラのレンダリング比較</h1>
<p>Blender {escape(meta['blender'])}　{size} px　CPU {meta['threads']} スレッド　最大 {meta['max_bounces']} バウンス</p>
<small>{escape(meta.get('cpu',''))}　{escape(meta['platform'])}</small>
<section>
<figure><img alt="Astra による試写" src="{image('astra.png')}"><figcaption><h2>Astra6.3 Ultra · {spp} spp</h2>
<strong>{cpu['median_seconds']:.3f} 秒</strong>PNG PSNR / SSIM　{metric(cpu)}<br><small>各回（秒）　{times(cpu)}</small></figcaption></figure>
<figure><img alt="Cycles による同一サンプル数の試写" src="{image('cycles.png')}"><figcaption><h2>Cycles · {spp} spp</h2>
<strong>{cycles['median_seconds']:.3f} 秒</strong>PNG PSNR / SSIM　{metric(cycles)}<br><small>各回（秒）　{times(cycles)}</small></figcaption></figure>
<figure><img alt="比較基準用の Cycles 画像" src="{image('reference.png')}"><figcaption><h2>Cycles · {ref} spp</h2>
<strong>{data['reference_seconds']:.3f} 秒</strong>画質の比較基準<br><small>単発測定。速度比の計算から除外</small></figcaption></figure>
</section>
<article><h2>線形 EXR での画質と所要時間</h2>
<p>{conclusion}</p>
<div style="overflow-x:auto"><table><thead><tr><th>エンジン</th><th>spp</th><th>中央値（秒）</th><th>RGB RMSE ↓</th><th>Y SSIM ↑</th><th>判定</th></tr></thead><tbody>{rows}</tbody></table></div>
<p>Cycles {ref} spp を参照画像として、Cycles {spp} spp 以下の RGB RMSE と、同等以上の輝度 SSIM を目標にしました。
各設定の指標は {len(cpu['seconds'])} 回の平均です。測定した設定同士で比較し、設定間の時間は推定していません。</p>
<p>32 ビット浮動小数点のシーンリニア RGB を使い、1 を超えるハイライトも計算に含めました。
SSIM の輝度は Rec.709 の係数で求め、安定化定数の基準値を 1 に固定しています。
この値は露出に依存します。明るい外れ値は RMSE に強く影響し、いずれの指標も HDR での見た目の一致を保証しません。</p>
</article>
<article><h2>初回と反復時の時間</h2>
<p>共通のシーン生成は {data['scene_build_seconds']:.3f} 秒でした。同じ Blender プロセスで Astra、Cycles の順に初回を実行しました。
それぞれの設定処理は {cpu['cold_setup_seconds']*1000:.2f} ミリ秒と {cycles['cold_setup_seconds']*1000:.2f} ミリ秒、
最初のレンダリングは {cpu['cold_seconds']:.3f} 秒と {cycles['cold_seconds']:.3f} 秒です。Blender の起動時間は含みません。</p>
<p>その後、{spp} spp の実行順を交互に入れ替えて各 {len(cpu['seconds'])} 回測定しました。反復時の時間比（Cycles ÷ Astra）は
{data['cycles_over_astra_median']:.2f} 倍です。時間は Blender のレンダリング呼び出しから復帰までの中央値で、
シーン作成とファイル保存は計測外です。デノイズと適応サンプリングを無効にし、
反復時の乱数シードを {meta['seed']}、参照画像のシードを {data['reference_seed']} に固定しました。反復は速度測定用です。</p>
<p>上部の写真と PSNR・SSIM は各エンジンの反復 1 回目の 8 ビット PNG から取得しました。
{escape(meta['transform'])}（{escape(meta['look'])}）適用後の RGB 全成分から PSNR を、輝度信号から SSIM を計算しました。
PNG、EXR とも SSIM には 11 × 11 ピクセルのガウス窓（σ = 1.5）を使い、周囲 5 ピクセルを除いて平均しました。</p>
<p>基準の Cycles 画像にもノイズが残ります。この結果が示すのは、このシーンと設定での時間と基準画像との差です。</p></article></main></html>"""
    (path/'comparison.html').write_text(html,encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results',type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.results),indent=2))
