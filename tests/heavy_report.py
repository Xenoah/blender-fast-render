# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a standalone Japanese summary from the raw Pelagos test outputs."""
import base64
import csv
import json
import re
import statistics
import sys
from pathlib import Path
from html import escape

JOBS = {
    'fhd_astra':('Astra CPU','full','CPU',1920,32),
    'fhd_cycles':('Cycles CPU','full','CYCLES',1920,32),
    'uhd_astra':('Astra CPU','full','CPU',3840,8),
    'cpu':('Astra CPU','frames','CPU',640,16),
    'cycles':('Cycles CPU','frames','CYCLES',640,16),
    'ref':('Cycles 参照','frames','CYCLES',640,128),
    'gl':('OpenGL','frames','GL',640,4),
    'vk':('Vulkan','frames','VULKAN',640,4)
}


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def embed(path):
    return 'data:image/png;base64,'+base64.b64encode(path.read_bytes()).decode('ascii')


def measurements(root):
    result={}
    for k,(name,folder,backend,width,spp) in JOBS.items():
        proc=read(root/'logs'/(k+'.json'))
        log=(root/'logs'/(k+'.log')).read_text(encoding='utf8',errors='replace')
        data=read(root/folder/(k+'.json'))
        rows=data['measurements']
        cfg=(data['backend'],data['width'],data['height'],data['samples'],data['seed'],data['threads'],data['bounces'])
        assert cfg==(backend,width,width*9//16,spp,1042 if k=='ref' else 42,4,6)
        assert proc['exit_code']==0 and 'FINISHED '+k in log and 'Falling back' not in log
        assert data['objects']==738 and data['lights']==5 and data['camera_mm']==50
        assert not data['adaptive'] and not data['denoise'] and data['filter']=='BOX' and not data['all_lights']
        assert len(rows)==(4 if k in ('cpu','cycles') else 1) and rows[0]['phase']=='cold'
        times=[r['seconds'] for r in rows]
        assert min(times)>0
        parsed=re.findall(r'Astra6.3 Ultra (\w+) \| (\d+)x(\d+) (\d+) spp \| (\d+) tris \| export ([.\d]+)s \| backend ([.\d]+)s \| write ([.\d]+)s',log)
        if backend!='CYCLES':
            assert len(parsed)==len(times)
            assert all(r[0]==backend and int(r[1])==width and int(r[3])==spp and int(r[4])==1093536
                       for r in parsed)
        if k in ('gl','vk'):
            assert 'llvmpipe' in log
        result[k]=dict(name=name,initial=times[0],repeats=times[1:],seconds=statistics.median(times[1:] or times),
                       peak_mib=proc['peak_rss_mib'],wall=proc['wall_seconds'],cpu=proc['cpu_seconds'],
                       width=width,height=width*9//16,spp=spp,settings=data,
                       astra_stages=[dict(export=float(a),backend=float(b),write=float(c)) for *_,a,b,c in parsed])
    return result


def memory(root,result):
    # Common axes. Samples are single-process Linux VmRSS, before and after rendering included.
    series=[('fhd_astra','#f1bc6c'),('fhd_cycles','#89c3f2'),('uhd_astra','#62d5c3')]
    tw=max(result[k]['wall'] for k,_ in series)
    ymax=200*(int(max(result[k]['peak_mib'] for k,_ in series)/200)+1)
    content=[]
    for i in range(5):
        y=230-i*50
        content.append(f'<path d="M65 {y} H915" stroke="#304450"/><text x="52" y="{y+5}" text-anchor="end">{ymax*i/4:.0f}</text>')
        content.append(f'<text x="{65+i*212.5}" y="255" text-anchor="middle">{tw*i/4:.0f}s</text>')
    for k,color in series:
        with (root/'logs'/(k+'.csv')).open() as f:
            points=[(65+float(r['seconds'])/tw*850,230-float(r['rss_mib'])/ymax*200) for r in csv.DictReader(f)]
        assert len(points)>4
        poly=' '.join(f'{x:.1f},{y:.1f}' for x,y in points)
        content.append(f'<polyline points="{poly}" stroke="{color}" stroke-width="2" fill="none" opacity=".9"/>')
    return '<svg role="img" aria-label="プロセスの経過秒数と常駐メモリー MiB" viewBox="0 0 960 275" fill="#adc6cf" font-size="14">'+''.join(content)+'</svg>'


def report(root):
    result=measurements(root)
    q=read(root/'frames/quality.json')
    full=read(root/'full/quality.json')
    assert all(q[k]['width']==640 and q[k]['height']==360 for k in q)
    assert all('spikes' in full[k] for k in ['fhd_astra','fhd_cycles','uhd_astra'])
    cpu,cy=result['cpu'],result['cycles']
    fa,fc,ul=result['fhd_astra'],result['fhd_cycles'],result['uhd_astra']
    meta=fa['settings']
    rmse,ssim='rgb_rmse','y_ssim'
    match=q['cpu_1'][rmse]<=q['cycles_1'][rmse] and q['cpu_1'][ssim]>=q['cycles_1'][ssim]
    exact=all(q[x]['changed_channels']==0 for x in q if x.startswith(('cpu_','cycles_')))
    overview=dict(geometry_triangles=1093536,measurements=result,
                  repeat_pixels_identical=exact,matches_640_metrics=match,
                  fhd_equal_spp_ratio=fc['seconds']/fa['seconds'],
                  repeat_equal_spp_ratio=cy['seconds']/cpu['seconds'],quality_640=q,quality_full=full)
    (root/'summary.json').write_text(json.dumps(overview,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf8')
    rows=''
    for k in ['fhd_astra','fhd_cycles','uhd_astra']:
        j=result[k]
        rows+=f"""<tr><th>{j['name']}</th><td>{j['width']} × {j['height']}</td><td>{j['spp']}</td>
<td><strong>{j['seconds']:.2f} 秒</strong></td><td>{j['peak_mib']:.1f} MiB</td><td>{j['wall']:.2f} 秒</td></tr>"""
    warm=''
    for k in ['cpu','cycles']:
        j=result[k]
        warm+=f"""<tr><th>{j['name']}</th><td>{j['initial']:.2f}</td><td>{'　'.join(f'{v:.2f}' for v in j['repeats'])}</td>
<td><strong>{j['seconds']:.2f}</strong></td><td>{j['peak_mib']:.1f}</td><td>{q[k+'_1'][rmse]:.5f}</td>
<td>{q[k+'_1'][ssim]:.5f}</td></tr>"""
    regions=''
    for tag,title in [('globe','海と金属の大陸'),('saturn','縞模様と環'),('glass','琥珀色のガラス')]:
        ref=embed(root/'regions'/(tag+'.png'))
        regions+=f'<figure><img src="{ref}" alt="{title}"><figcaption>{title}　128 spp</figcaption>'
        for k in ('fhd_astra','fhd_cycles'):
            m=full[k][tag]
            regions+=f'<div class="stat">{result[k]["name"]}<span>{m[rmse]:.4f}　{m[ssim]:.4f}</span></div>'
        regions+='</figure>'
    # A result on the whole reduced frame can hide a much larger local error.
    glass_a=full['fhd_astra']['glass']
    glass_c=full['fhd_cycles']['glass']
    region_verdict = (f"琥珀色の球の RMSE は Astra {glass_a[rmse]:.4f}、Cycles {glass_c[rmse]:.4f} でした。"
        + ("この領域では両指標とも Cycles が参照画像に近く、全体で同等画質と判断することはできません。"
           if glass_a[rmse]>glass_c[rmse] and glass_a[ssim]<glass_c[ssim] else
           "全画面の画質が同等かどうかをこの領域だけから判断することはできません。"))
    gl=''
    for k in ('gl','vk'):
        j=result[k]
        gl+=f"""<tr><th>{j['name']} · Mesa</th><td>{j['seconds']:.2f} 秒</td><td>{j['peak_mib']:.1f} MiB</td>
<td>{q[k][rmse]:.5f}</td><td>{q[k][ssim]:.5f}</td></tr>"""
    first='Astra CPU' if fa['seconds']<fc['seconds'] else 'Cycles CPU'
    delta=abs(fa['seconds']-fc['seconds'])
    verdict='両指標で Astra が Cycles 16 spp と同等以上でした。' if match else 'Astra は Cycles 16 spp に対する両指標の同時達成には至りませんでした。'
    repeat='すべて同一の画素値でした。' if exact else '差がありました。詳細は quality.json に記載しています。'
    title='Pelagos　高負荷レンダリング試験'
    style=(Path(__file__).parent/'heavy.css').read_text(encoding='utf8')
    html=f"""<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{style}</style></head><body><main>
<header><strong>ASTRA 6.3 ULTRA</strong><span>6.3.1　/　BLENDER {meta['blender']}　/　LINUX</span></header>
<h1>Pelagos</h1><div class="sub">天球儀を使った高負荷レンダリング試験</div>
<p>球体、目盛、星、軌道環を含む 1,093,536 三角形のシーン。5 灯の面光源と最大 6 バウンスで、金属・ガラス・エナメルを描画しました。</p>
<div class="compare" id="cmp">
<img src="{embed(root/'full/fhd_cycles.png')}" alt="Cycles CPU 32 spp">
<img class="upper" src="{embed(root/'full/fhd_astra.png')}" alt="Astra CPU 32 spp">
<div class="divider"></div><span class="left">Astra CPU</span><span class="right">Cycles CPU</span></div>
<label>下のスライダーで境界を動かして比較できます。両方ともフル HD、32 spp、AgX 表示です。
<input type="range" min="0" max="100" value="52" aria-label="左側の Astra 画像の表示率" oninput="document.getElementById('cmp').style.setProperty('--split',this.value+'%')"></label>
<h2>フル HD と 4K の実測</h2>
<div class="scroll"><table><thead><tr><th>処理方式</th><th>出力解像度</th><th>spp</th><th>描画</th><th>最大 RSS</th><th>起動から終了</th></tr></thead><tbody>{rows}</tbody></table></div>
<p>フル HD の単発測定では {first} が {delta:.2f} 秒先に描画を終えました。4K は Astra CPU 単独の負荷試験です。フル HD 32 spp と 4K 8 spp はそれぞれ 66,355,200 本の一次光線を生成します。解像度とサンプル数が異なるため、画質は同一ではありません。</p>
<p>描画は Blender のレンダー呼び出し全体で、Astra のシーン変換、BVH 構築、積分、Combined 書き込みを含みます。最大 RSS は Linux の wait4 が報告したプロセスの常駐メモリーです。プロセス時間には起動、シーン読込、PNG と EXR の保存、終了を含みます。</p>
<section><h3>メモリー使用量の推移　MiB</h3>
<div class="legend"><span>● Astra フル HD</span><span>● Cycles フル HD</span><span>● Astra 4K</span></div>
{memory(root,result)}<small>横軸はプロセス起動からの秒数です。約 0.25 秒間隔の RSS で、瞬間的なピークは表の値と異なる場合があります。</small></section>
<h2>フル HD の細部を検査</h2>
<p>試し描きの段階で決めた 3 カ所を、同じフル HD カメラで Cycles CPU 128 spp、シード 1042 により追加描画しました。各部の参照画像の下に、32 spp での <b>RGB RMSE ↓　輝度 SSIM ↑</b> を示します。局所比較のため、全画面の画質を保証する値ではありません。</p>
<div class="regions">{regions}</div>
<p>{region_verdict}</p>
<h2>反復の安定性と全画面の誤差</h2>
<p>640 × 360、16 spp。初回から同じ Blender プロセスで 3 回繰り返し、各方式を別々に測りました。エンジンごとに初回を含む 4 枚の線形 EXR を照合した結果、{repeat}</p>
<div class="scroll"><table><thead><tr><th>処理方式</th><th>初回 秒</th><th>反復 3 回 秒</th><th>中央値 秒</th><th>RSS MiB</th><th>RMSE ↓</th><th>SSIM ↑</th></tr></thead><tbody>{warm}</tbody></table></div>
<p>同解像度の Cycles CPU 128 spp、別シード 1042 を基準としました。{verdict}　この比較では固定シードのため、反復は時間のばらつきと再現性を調べるものです。マシンの負荷は変動します。</p>
<figure class="reference"><img src="{embed(root/'frames/ref.png')}" alt="参照画像"><figcaption>Cycles CPU 128 spp　640 × 360　{result['ref']['seconds']:.2f} 秒</figcaption></figure>
<h2>ソフトウェアドライバーでの動作確認</h2>
<div class="scroll"><table><thead><tr><th>処理方式</th><th>描画</th><th>最大 RSS</th><th>RMSE ↓</th><th>SSIM ↑</th></tr></thead><tbody>{gl}</tbody></table></div>
<p>640 × 360、各 4 spp、単発。OpenGL と Vulkan は CPU 上の Mesa llvmpipe を使用。物理 GPU の速度、Windows、RTX、OptiX、DLSS は今回の試験範囲外です。自動 CPU 切り替えは無効です。</p>
<h2>測定条件</h2>
<p>Linux x86-64、{escape(meta['cpu'])}、4 スレッド指定。Astra 6.3.1 配布版を新規プロファイルへインストール。シーン内のメッシュは 732 個。Astra CPU は 16 × 16 タイルで既定の光源サンプリングを使用。Cycles CPU は BOX フィルター幅 1。シード 42、適応サンプリングとデノイズはオフです。</p>
<p>誤差は 32 ビット浮動小数点のシーンリニア EXR を使用。HDR をクリップせず RGB の全成分で RMSE、Rec.709 輝度で SSIM を計算しました。SSIM は 11 × 11 ガウス窓、σ 1.5、基準値 1。点状のノイズやガラスの近似が誤差に影響します。Astra は理想屈折を用い、ガラスを影の計算では遮蔽物として扱います。</p>
<footer>PELAGOS　　/　　ASTRA RENDER TEST　　·　　6.3.1</footer></main></body></html>"""
    (root/'report.html').write_text(html,encoding='utf8')
    for k,j in result.items():
        print(k,round(j['seconds'],3),round(j['peak_mib'],1))
    print('Initial and repeats identical',exact,'Both quality tests passed at 640',match)


if __name__=='__main__':
    report(Path(sys.argv[1]))
