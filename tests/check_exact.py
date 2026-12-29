# SPDX-License-Identifier: GPL-3.0-or-later
"""Analyze paired linear EXRs. The output HTML embeds real Blender PNGs only."""
import ast
import base64
import hashlib
import json
from pathlib import Path
import re
from statistics import median
import sys

import numpy as np
import OpenEXR


def rgb(path, size):
    with OpenEXR.File(str(path)) as img:
        arr=img.channels()['RGB'].pixels
        assert arr.dtype==np.float32 and arr.shape==(size[1],size[0],3)
        assert np.isfinite(arr).all() and np.ptp(arr)>0
        return np.ascontiguousarray(arr)


def md(frame):
    return hashlib.sha256(frame.view(np.uint8)).hexdigest()


def json_file(path):
    return json.loads(path.read_text(encoding='utf8'))


def tally(root,group):
    d=root/group
    detail=group in ('detail','pearl')
    p=d/(group+'.json' if detail else 'new.json')
    before=root/('full' if detail else group)
    full=group!='small'
    data=json_file(p)
    prev=json_file(before/'prior.json')
    for key in ('blender','cpu','threads','size','spp','seed','bounces','mode','tile'):
        assert data[key]==prev[key],key
    assert data['mode']=='FIXED' and data['threads']==4 and data['bounces']==6
    assert data['addon']==[6,3,3] and prev['addon']==[6,3,2]
    logs=root/'logs'
    name=group if detail else group+'_new'
    monitor=json_file(logs/(name+'.json'))
    assert monitor['exit_code']==0
    log=(logs/(name+'.log')).read_text().splitlines()
    assert data['rows']==[json.loads(x[7:]) for x in log if x.startswith('RESULT ')]
    stats=[ast.literal_eval(l.split(' stats ',1)[1]) for l in log if l.startswith('blender-fast-render CPU stats ')]
    assert len(stats)==len(data['rows'])
    samples=np.prod(data['size']).item()*data['spp']
    prior=prev['rows'][0]['seconds']
    frames={}
    old=rgb(before/'prior.exr',data['size'])
    previous=old
    for r,st in zip(data['rows'],stats):
        f=r['stem']
        assert st['reused_samples']+st['paths']==samples
        got=rgb(d/r['exr'],data['size'])
        change=int(np.count_nonzero((got!=old).any(axis=2)))
        if f.startswith('paint'):
            assert 0<st['paths']<samples and change>0 and np.any(got!=previous)
        if f.startswith('still'):
            assert st['paths']==0
        if f=='cold' or f.startswith('oracle'):
            assert st['paths']==samples
        if f=='cold' or f.startswith('still'):
            assert not change and md(got)==md(old)
        frames[f]=dict(rgb_sha256=md(got),changed_pixels_vs_prior=change,
                       seconds=r['seconds'],new_paths=st['paths'],reused_paths=st['reused_samples'])
        previous=got
    for a,b in [('paint2','oracle')]+([] if full else [('paint0','oracle0'),('paint1','oracle1')]):
        assert frames[a]['rgb_sha256']==frames[b]['rgb_sha256'],(group,a,b)
    paint=median(frames['paint'+str(i)]['seconds'] for i in range(3))
    still=median(frames['still'+str(i)]['seconds'] for i in range(3))
    oracle=frames['oracle']['seconds']
    cold=frames['cold']['seconds']
    return dict(width=data['size'][0],spp=data['spp'],peak_rss_mib=monitor['peak_rss_mib'],
        old=prior,old_rgb_sha256=md(old),cold=cold,cold_reduction_pct=100*(1-cold/prior),
        paint_median=paint,still_median=still,oracle=oracle,
        paint_reduction_pct=100*(1-paint/oracle),still_reduction_pct=100*(1-still/oracle),
        paired_final_reduction_pct=100*(1-frames['paint2']['seconds']/oracle),
        retraced_pct=100*frames['paint2']['new_paths']/samples,frames=frames)


def summarize(root):
    results={group:tally(root,group) for group in ('full','detail','pearl','small')}
    results['colors']={}
    for folder,log in [('old','oldcolor'),('new','color')]:
        text=(root/f'tests/{log}.log').read_text()
        for key,miss,error in re.findall(r'(\w+) color target misses (\d+) max error ([0-9.eE+-]+)',text):
            frame=rgb(root/f'proof/{folder}/{key}-materials.exr',(256,256))
            results['colors'][folder+'_'+key]=dict(missed=int(miss),max_error=float(error),
                sha256=md(frame))
    assert results['colors']['old_CPU']['missed']==13
    for key in ('CPU','GL','VULKAN'):
        assert results['colors']['new_'+key]['missed']==0
    (root/'summary.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
    return results


def report(root,data):
    def image(path):
        enc=base64.b64encode((root/path).read_bytes()).decode()
        return f'data:image/png;base64,{enc}'
    def table(head,rows):
        return ('<div class="scroll"><table><thead><tr>'+''.join(f'<th>{h}</th>' for h in head)+'</tr></thead><tbody>'
                +''.join(f'<tr><th scope="row">{r[0]}</th>'+''.join(f'<td>{v}</td>' for v in r[1:])+'</tr>' for r in rows)
                +'</tbody></table></div>')
    css=Path(__file__).with_name('heavy.css').read_text()
    full=data['full']
    names={'full':'環のある惑星の縞','detail':'小さな銀の衛星','pearl':'文字盤の目盛り 1 個','small':'惑星の縞 · 640 × 360'}
    rows=[]
    pairs=[]
    for key,name in names.items():
        group=data[key]
        rows.append([name,f"{group['oracle']:.3f}",f"{group['paint_median']:.3f}",
                     f"{group['paint_reduction_pct']:.2f}%",f"{group['retraced_pct']:.2f}%",
                     f"{group['frames']['paint2']['changed_pixels_vs_prior']:,}"])
        pairs.append([name,*(f"{group['frames']['paint'+str(i)]['seconds']:.3f}" for i in range(3)),
                      f"{group['paired_final_reduction_pct']:.2f}%",'0'])
    colors=data['colors']
    ctable=[]
    for k,label in [('old_CPU','6.3.2 CPU'),('new_CPU','6.3.3 CPU'),('new_GL','6.3.3 Mesa OpenGL'),('new_VULKAN','6.3.3 Mesa Vulkan')]:
        ctable.append([label,16-colors[k]['missed'],colors[k]['missed'],f"{colors[k]['max_error']:.5f}"])
    page=f'''<!DOCTYPE html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>blender-fast-render 6.3.3 | カラーと差分レンダリングの実測</title>
<style>{css}
:root{{--page:#0b1016;--aqua:#72dcce;--warm:#f5c476;--muted:#b6c5d5}}
h1{{font:650 clamp(28px,4vw,55px)/1.32 system-ui;letter-spacing:-.035em}}
.pair{{display:grid;grid-template-columns:1fr 1fr;gap:16px;max-width:560px;margin:auto}}.pair img{{border-radius:4px}}code{{color:var(--aqua)}}
td,th{{padding:10px}}.caption{{font-size:14px}}
</style><body><main>
<header><strong>blender-fast-render　 6.3.3</strong><span>BLENDER 4.3.2　 /　 LINUX　 /　 CPU</span></header>
<h1>色を変えたとき、どこまで<br>計算し直す必要があるか</h1>
<p>109 万三角形の天球儀を 1920 × 1080、全画素 32 サンプルで検証。初回は旧版 {full['old']:.2f} 秒から新版 {full['cold']:.2f} 秒へ、<b>{full['cold_reduction_pct']:.1f}% 短縮</b>しました。前回の計算が使える色変更は変更範囲に応じて結果が変わります。初回の 97% 短縮は未達です。</p>
<figure><div class="compare" id="pair">
<img src="{image('full/paint2.png')}" alt="縞を緑色へ変更した後のレンダー">
<img class="upper" src="{image('full/cold.png')}" alt="元の銅色の縞">
<div class="divider"></div><span class="left">変更前</span><span class="right">縞を変更</span></div>
<input type="range" id="slider" min="0" max="100" value="52" oninput="document.getElementById('pair').style.setProperty('--split',this.value+'%')">
<label for="slider">つまみを動かして、右上の惑星の縞と金属面への映り込みを確認できます。</label></figure>
<h2>変更した色の影響を受けた画素だけ再計算</h2>
{table(['色を変えた箇所','全計算（秒）','差分中央値（秒）','時間短縮','再計算した画素','RGB 変化画素数'],rows)}
<p>各行で同じ材質を青、紫、緑の順に 3 回変更しました。全計算は最後の緑の状態を同じ新版で 1 回描き直した時間です。再計算した画素には反射・屈折先の材質が変わった画素や、結果の色が変わらなかった画素も含みます。RGB 変化画素数は変更前と緑を比較した値です。上 3 行がフル HD です。</p>
<h3>個別の時間と全計算との照合</h3>
{table(['変更箇所','青（秒）','紫（秒）','緑（秒）','緑の時間短縮','緑の RGB 不一致'],pairs)}
<p>緑の色は差分計算と全画素再計算で同じです。フル HD は緑の 1 色、640 × 360 は全 3 色を照合しました。単精度の線形 EXR から取り出した RGB のバイト列を照合し、初回も旧版と完全一致しました。既存の白色化を直したシーンでは旧版から色が変わります。</p>
<section><h3>一度も色を変えなかった場合</h3>
<p>同じフル HD 画像の再表示は 3 回の中央値 {full['still_median']:.3f} 秒でした。再追跡した光線は 0 本です。初回の計算を省ける数値ではありません。カメラ、形状、ライト、テクスチャの内容が変わると全画素を更新します。</p></section>
<h2>白くなる問題を 16 色で再現</h2>
<div class="pair"><figure><img alt="旧版の結果" src="{image('proof/old/CPU-materials.png')}"><figcaption>6.3.2　13 色が不一致</figcaption></figure>
<figure><img alt="新版の結果" src="{image('proof/new/CPU-materials.png')}"><figcaption>6.3.3　全色が許容範囲内</figcaption></figure></div>
{table(['実装','合格','不一致','最大 RGB 誤差'],ctable)}
<p>RGB、Mix、画像、カラー属性、Object Info、発光などを含むテストです。中央領域の線形 RGB の平均を期待値と比較し、最大誤差 0.008 以下を合格としました。意図した白も保持しました。任意のノード構成や、ユーザーの実ファイルに対する検証ではありません。</p>
<h2>使い方</h2>
<p><b>CPU → CPU Sampling → Fixed</b> を選び、<b>Incremental CPU</b> と <b>Reuse CPU BVH</b> をオンにします。<b>Color Source → Material</b> でノードの色を読み取ります。ビューポートの表示色を使う場合は Viewport または Object を選択してください。</p>
<p class="caption">AMD EPYC 9V74、Linux x86-64、4 スレッド、面光源 5 灯、6 バウンス、固定シード 42。適応終了とフィルターは無効。初回は新しい Blender プロセスで各版 1 回。シーン変換と結果転送を含み、起動とファイル保存は除外しました。マシンの負荷により時間は変動します。Windows 実機や物理 GPU、RTX、DLSS の性能は未確認です。</p>
<footer>blender-fast-render　 /　 6.3.3 <span>PELAGOS　 /　 CPU FIXED</span></footer></main></body></html>'''
    (root/'report.html').write_text(page,encoding='utf8')


if __name__=='__main__':
    root=Path(sys.argv[1])
    report(root,summarize(root))
