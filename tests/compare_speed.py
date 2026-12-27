# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify the Pelagos speed evidence and generate a portable, local HTML report."""
import ast
from base64 import b64encode
import hashlib
import json
from pathlib import Path
from statistics import median
import sys

import numpy as np
from analyze import compare, load_exr
from heavy_regions import ROIS

MODES = {'prior':'6.3.1', 'fixed':'6.3.2 Fixed', 'guided':'6.3.2 Adaptive + Filter'}


FULL_MODES = {**MODES,'balanced':'6.3.2 最小 8・しきい値 0.16'}


def read_json(path):
    return json.loads(path.read_text(encoding='utf8'))


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2)+'\n', encoding='utf8')


def timing(folder, group, mode):
    settings = read_json(folder/group/f'{mode}.json')
    monitor = read_json(folder/'logs'/f'{mode}_{group}.json')
    log = (folder/'logs'/f'{mode}_{group}.log').read_text(encoding='utf8')
    assert monitor['exit_code']==0 and settings['backend']=='CPU'
    assert settings['addon']==[6,3,1 if mode=='prior' else 2]
    assert (settings['width'],settings['height'],settings['samples'])==(
        (1920,1080,32) if group=='full' else (640,360,16))
    assert [settings[key] for key in ('seed','threads','bounces','lights','all_lights')]==[42,4,6,5,False]
    measures = settings['measurements']
    assert measures==[json.loads(x[8:]) for x in log.splitlines() if x.startswith('MEASURE ')]
    assert len(measures)==(1 if group=='full' else 4)
    assert [r['phase'] for r in measures]==['cold']+['warm']*(len(measures)-1)
    adaptive = mode in ('guided','balanced')
    mode_id = 'GUIDED' if adaptive else 'FIXED'
    minimum,threshold=(8,.16) if mode=='balanced' else (4,.24)
    stats=[ast.literal_eval(x.split('stats ',1)[1]) for x in log.splitlines() if x.startswith('Astra CPU stats ')]
    if mode!='prior':
        assert len(stats)==len(measures)
        assert [s['reused'] for s in stats]==[False]+[True]*(len(measures)-1)
        assert len({s['paths'] for s in stats})==1
        opts, = [x.split() for x in log.splitlines() if x.startswith('CPU OPTIONS ')]
        assert opts[2]==mode_id and int(opts[3])==minimum and abs(float(opts[4])-threshold)<1e-5
    samples = stats[0]['mean_spp'] if stats else settings['samples']
    if not adaptive:
        assert samples==settings['samples']
    return dict(cold=measures[0]['seconds'], warm=[r['seconds'] for r in measures[1:]],
                max_spp=settings['samples'], mean_spp=samples, cpu_sampling=mode_id,
                min_spp=minimum if adaptive else None, threshold=threshold if adaptive else None,
                stats=stats, peak_rss_mib=monitor['peak_rss_mib'])


def gain(base, seconds):
    return dict(ratio=base/seconds, throughput_pct=100*(base/seconds-1), saved_pct=100*(1-seconds/base))


def y(rgb):
    return float(rgb.mean(axis=(0,1)) @ np.array([.2126,.7152,.0722]))


def delta(a, b):
    return dict(max_abs=float(np.max(np.abs(a-b))), changed=int(np.count_nonzero(a!=b)),
                mean_y_delta_pct=100*(y(b)/y(a)-1))


def quality(a, b, reference):
    return dict(fixed=compare(a,reference),guided=compare(b,reference),
                mean_y={k:y(v) for k,v in [('fixed',a),('guided',b),('reference',reference)]},
                y_delta_pct=100*(y(b)/y(a)-1))


def summarize(root):
    result = dict(scene_sha256=hashlib.sha256((root/'Pelagos.blend').read_bytes()).hexdigest())
    assert result['scene_sha256']==hashlib.sha256((root/'reverse/Pelagos.blend').read_bytes()).hexdigest()
    ref_config=read_json(root/'frames/ref.json')
    assert (ref_config['backend'],ref_config['samples'],ref_config['seed'])==('CYCLES',128,1042)
    for group in ('frames','full'):
        rows = {}
        for mode in (FULL_MODES if group=='full' else MODES):
            item=timing(root,group,mode)
            if group=='frames':
                second=timing(root/'reverse',group,mode)
                assert second['mean_spp']==item['mean_spp']
                item['second_run']=second
                item['median']=median(item['warm']+second['warm'])
            rows[mode]=item
            for field in ('cold','median') if group=='frames' else ('cold',):
                item[field+'_gain']=gain(rows['prior'][field],item[field])
        result[group]=rows
    ref=load_exr(root/'frames/ref.exr',(640,360))
    small={m:load_exr(root/'frames'/f'{m}_1.exr',(640,360)) for m in MODES}
    result['checks']={'frames':delta(small['prior'],small['fixed'])}
    assert not result['checks']['frames']['changed']
    result['quality']={'frames':quality(small['fixed'],small['guided'],ref)}
    for group,size in [('frames',(640,360)),('full',(1920,1080))]:
        for base in ([root,root/'reverse'] if group=='frames' else [root]):
            for m in (FULL_MODES if group=='full' else MODES):
                for row in read_json(base/group/f'{m}.json')['measurements']:
                    f=base/group/row['exr']
                    rgb=load_exr(f,size)
                    if group=='frames':
                        assert np.array_equal(small[m],rgb), f
                    if group=='full' and m=='prior':
                        old=rgb
                    elif group=='full' and m=='fixed':
                        result['checks']['full']=delta(old,rgb)
                        assert not result['checks']['full']['changed']
                        fixed=rgb
                    elif group=='full' and m in ('guided','balanced'):
                        key = 'quality' if m=='guided' else 'balanced_quality'
                        result.setdefault(key,{})
                        result['checks']['full_'+m]=delta(fixed,rgb)
                        for name,(x,yy,w,h) in ROIS.items():
                            target=load_exr(root/f'regions/{name}.exr',(w,h))
                            result[key][name]=quality(fixed[yy:yy+h,x:x+w],rgb[yy:yy+h,x:x+w],target)
    for mode in ('FIXED','GUIDED'):
        settings=read_json(root/'studio'/mode/'astra.json')
        assert settings['cpu_sampling']==mode and settings['records'][0]['samples']==16
    camera_ref=read_json(root/'studio/reference.json')['records'][0]
    assert (camera_ref['backend'],camera_ref['seed'],camera_ref['samples'])==('CYCLES',1042,128)
    result['quality']['studio']=quality(
        *(load_exr(root/'studio'/f,(384,240)) for f in ('FIXED/astra.exr','GUIDED/astra.exr','reference.exr')))
    save(root/'summary.json',result)
    return result


def table(columns,rows):
    head=''.join(f'<th>{c}</th>' for c in columns)
    body=''.join(f'<tr><th scope="row">{r[0]}</th>'+''.join(f'<td>{t}</td>' for t in r[1:])+'</tr>' for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def report(root,data):
    def png(path):
        return 'data:image/png;base64,'+b64encode((root/path).read_bytes()).decode('ascii')

    def row(group,m):
        a=data[group][m]
        if group=='full':
            times=[f"{a['cold']:.2f} 秒"]
            gain=a['cold_gain']
        else:
            times=[f"{a['cold']:.2f} / {a['second_run']['cold']:.2f}",f"{a['median']:.2f} 秒"]
            gain=a['median_gain']
        return [FULL_MODES[m],f"{a['mean_spp']:.2f}",*times,f"{gain['ratio']:.2f} 倍",
                f"{gain['throughput_pct']:+.1f}%", f"{gain['saved_pct']:.1f}%",
                f"{a['peak_rss_mib']:.0f} MiB" if group=='full' else
                f"{min(a['warm']+a['second_run']['warm']):.2f} 〜 {max(a['warm']+a['second_run']['warm']):.2f}"]

    labels={'frames':'全体 640 × 360','globe':'地球儀','saturn':'環のある惑星','glass':'ガラス球','studio':'別シーン · カメラ'}
    qs=[]
    for name,q in data['quality'].items():
        qs.append([labels[name],*[f"{q[m][metric]:.4f}" for metric in ('rgb_rmse','y_ssim') for m in ('fixed','guided')],
                   f"{q['y_delta_pct']:+.1f}%"])
    balance=data['balanced_quality']
    comparisons=[[labels[k], f"{q['guided']['rgb_rmse']:.4f}", f"{q['guided']['y_ssim']:.4f}",
                  f"{q['y_delta_pct']:+.1f}%"] for k,q in balance.items()]
    gain=data['full']['guided']['cold_gain']
    exact=data['full']['fixed']['cold_gain']
    dy=data['checks']['full_guided']['mean_y_delta_pct']
    repeat=data['frames']['guided']['median_gain']
    css=Path(__file__).with_name('heavy.css').read_text(encoding='utf8')
    page=f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Astra6.3 Ultra 6.3.2 | CPU レンダリング速度と画質</title>
<style>{css}
h1{{font-size:clamp(58px,10vw,108px)}}th,td{{padding:11px 10px}}.sub{{margin-top:.5em}}.close{{line-height:1.6}}
</style><body><main><header><strong>ASTRA 6.3 ULTRA　 /　 6.3.2</strong><span>PELAGOS　 /　 CPU　 /　 LINUX</span></header>
<h1>{data['full']['guided']['cold']:.2f} <small style="font-size:.44em;color:inherit">秒</small></h1>
<div class="sub">109 万三角形の天球儀をフル HD で描画</div>
<p>旧版の初回は {data['full']['prior']['cold']:.2f} 秒。新しい Adaptive + Filter は画素ごとにサンプル数を変え、輪郭を考慮してノイズを抑えます。<strong>所要時間を {gain['saved_pct']:.1f}% 短縮</strong>し、画面全体の平均輝度は Fixed 比で {dy:+.1f}% 変化しました。既定の Fixed では旧版と全画素が一致し、時間を {exact['saved_pct']:.1f}% 短縮しました。</p>
<figure>
<div class="compare" id="pair">
<img src="{png('full/guided.png')}" alt="高速モードのレンダー">
<img class="upper" src="{png('full/fixed.png')}" alt="固定モードのレンダー">
<div class="divider"></div><span class="left">Fixed · 32 spp</span><span class="right">Adaptive + Filter · 平均 {data['full']['guided']['mean_spp']:.2f} spp</span></div>
<input type="range" min="0" max="100" value="52" id="slider" oninput="document.getElementById('pair').style.setProperty('--split',this.value+'%')">
<label for="slider">左右に動かすと同じ位置で比較できます。左端で全画面が高速モード、右端で固定モードになります。</label></figure>
<h2>1920 × 1080　初回の描画時間</h2>
{table(['CPU 方式','平均 spp','初回','速度比','処理速度増','時間短縮','最大 RSS'],[row('full',m) for m in FULL_MODES])}
<p>各方式で Blender を新しく起動し、上限 32 サンプル、最大 6 バウンスで各 1 回。実行順は旧版、高速、固定、最小 8 の順です。最後の行は同じ Adaptive + Filter で最小サンプル数としきい値を変えた場合です。倍率の基準は同じ環境で再測定した 6.3.1 です。1 回ずつのため、処理負荷の影響を含みます。</p>
<section><h3>「97% 高速化」の読み方</h3>
<p class="close">同じ時間に処理できる枚数が 97% 増えると 1.97 倍速です。今回の高速モードはフル HD の初回で {gain['ratio']:.2f} 倍、下の反復測定で {repeat['ratio']:.2f} 倍でした。時間を 97% 減らすには約 33.33 倍速が必要です。今回の条件では達成していません。</p></section>
<h2>640 × 360　繰り返し描画</h2>
{table(['CPU 方式','平均 spp','初回 2 回（秒）','反復中央値','速度比','処理速度増','時間短縮','反復範囲（秒）'],[row('frames',m) for m in MODES])}
<p>上限 16 サンプル。旧版 → 固定 → 高速、その逆順で、各方式に独立した Blender プロセスを使いました。各プロセスで初回の後に 3 回再描画し、速度比は反復 6 回の中央値から算出。再利用したのは同じ頂点列から作った BVH です。全画素の光線を毎回追跡しています。</p>
<h2>画質をどこまで保てたか</h2>
<p>固定モードはフル HD と 640 × 360 の両方で、旧版に対する線形 EXR の RGB 最大絶対差が 0 でした。高速モードではノイズが減っても光沢やガラスの点状反射、暗部の細部が変わります。フル HD の環のある惑星では SSIM が上がりましたが、RGB の誤差は増えました。</p>
{table(['対象','RMSE 固定','RMSE 高速','SSIM 固定','SSIM 高速','平均輝度変化'],qs)}
<p>別シードの Cycles CPU 128 サンプルを参照。線形 RGB の RMSE は小さい方が、輝度の SSIM は大きい方が参照に近い値です。平均輝度変化は各領域の固定モード比です。フル HD の参照は事前に指定した 3 領域に限ります。640 × 360 はしきい値の選定にも使いました。カメラの作例は 384 × 240、上限 16 サンプル、最大 3 バウンスです。</p>
<h3>最小 8 サンプル、しきい値 0.16 の場合</h3>
{table(['フル HD の領域','RMSE','SSIM','平均輝度変化'],comparisons)}
<p>この設定の画面全体の平均輝度変化は {data['checks']['full_balanced']['mean_y_delta_pct']:+.1f}% です。どちらの高速設定も、一次光線が透過材に当たった画素は上限まで計算し、フィルターから除外します。透過材の多いシーンでは速度差が縮まります。</p>
<div class="regions">{''.join(f'<figure><img style="aspect-ratio:1.6" alt="{title}" src="{png("studio/"+p)}"><figcaption>{title}</figcaption></figure>' for title,p in [('Fixed','FIXED/astra.png'),('Adaptive + Filter','GUIDED/astra.png'),('Cycles 128 spp','reference.png')])}</div>
<h2>試すときの設定</h2>
<p>レンダープロパティで <b>Astra6.3 Ultra → CPU → CPU Sampling → Adaptive + Filter</b> を選択。Max Samples 32、Minimum Samples 4、Noise Threshold 0.24、Reuse CPU BVH オン。細部や明るさが気になるときは、最小サンプル数を増やすか Fixed に戻します。フィルター用の追加メモリーは 4K で約 411 MiB です。</p>
<h2>測定条件と限界</h2>
<p>Blender 4.3.2、Linux x86-64、AMD EPYC 9V74、4 スレッド、CPU のみ。Pelagos の 732 メッシュ、1,093,536 三角形、面光源 5 個。タイル 16、シード 42。レンダー呼び出しから結果返却までに、シーン変換、BVH 処理、積算、必要なフィルター処理を含めました。Blender 起動、ファイルの読み込みと保存は除外。最大 RSS は Blender プロセス全体の値です。表示は AgX、誤差は 32 ビット浮動小数点の EXR で計算しました。</p>
<p>他のシーンで同じ倍率や Cycles と同等の画質を保証する値ではありません。Windows 実機、物理 GPU、RTX、DLSS は速度試験の対象外です。</p>
<footer>ASTRA 6.3 ULTRA <span>6.3.1 → 6.3.2　 /　 CPU</span></footer></main></body></html>"""
    (root/'report.html').write_text(page,encoding='utf8')


if __name__=='__main__':
    folder=Path(sys.argv[1])
    summary=summarize(folder)
    report(folder,summary)
