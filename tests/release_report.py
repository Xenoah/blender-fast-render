# SPDX-License-Identifier: GPL-3.0-or-later
"""Assemble the camera, movement and GL evidence from the Linux release run."""
import base64
from html import escape
import json
from pathlib import Path
import sys
from analyze import analyze, compare, load_exr, load_png

folder = Path(sys.argv[1]).resolve()
report = analyze(folder)
size = tuple(report["size"])
motion = json.loads((folder / "motion/motion.json").read_text())
assert motion["passed"] and motion["astra"]["repeat_png_exr_pixels_identical"]
gl = json.loads((folder / "gl.json").read_text())["records"][0]
assert gl["backend"] == "GL" and gl["samples"] == report["samples"]
backend = next(line.split("Astra OpenGL: ",1)[1].strip() for line in
               (folder / 'verification/gl.log').read_text().splitlines() if line.startswith("Astra OpenGL: "))
if 'llvmpipe' not in backend:
    raise RuntimeError("This comparison template is for the Linux software-GL release test only")
load_png(folder / "gl.png", size)
linear_gl = compare(load_exr(folder / "gl.exr", size), load_exr(folder / "reference.exr", size))
preview = json.loads((folder / "preview.json").read_text())["records"][0]
load_png(folder / "preview.png", (1280,800))
(folder / 'gl-quality.json').write_text(json.dumps(dict(backend=backend, metrics=linear_gl),indent=2)+'\n')


def embedded(file):
    return 'data:image/png;base64,' + base64.b64encode((folder/file).read_bytes()).decode()


def frames(name, label):
    items = []
    for frame in motion[name]['frames']:
        n = frame['frame']
        path = f"motion/{name}_{n:02}.png"
        items.append(f'<figure><img src="{embedded(path)}" alt="{label} {n}"><figcaption>'
                     f'{label}　フレーム {n}　カメラ {motion["camera"][n-1]}<br>'
                     f'<small>局所的に明るい画素　{frame["bright_spikes"]}</small></figcaption></figure>')
    return '<section>'+''.join(items)+'</section>'


extra = f"""
<article><h2>比較条件とばらつき</h2>
<p>カメラ作例は 54,738 三角形、矩形光源 4 個、一定色の背景で構成しました。Astra の CPU 版では既定の影のサンプリングを使い、
最初の面で先頭の光源を個別に計算し、残りは寄与に応じて 1 個を選びました。
同じシーン、同じ画素数とサンプル数でも両エンジンの光線数は異なります。</p>
<p>クラウド上の Linux 環境で論理 CPU が 5 個、割り当て上限は 4 CPU 相当です。
反復時間は Astra {min(report['CPU']['seconds']):.3f}〜{max(report['CPU']['seconds']):.3f} 秒、
Cycles {min(report['CYCLES']['seconds']):.3f}〜{max(report['CYCLES']['seconds']):.3f} 秒です。
時間帯や環境の負荷による揺れがあるため、別のマシンやシーンでの速度比は変わります。
同一設定での反復画像は両エンジンとも線形 EXR 画素値が一致しました。</p></article>
<article><h2>ガラスの移動とカメラの切り替え</h2>
<p>160 × 100 px、16 spp、最大 5 バウンス、CPU 4 スレッド。同じガラス球を移動し、3 枚目でカメラを切り替えました。
Astra で切り替え後に 1 枚目を描き直し、PNG と線形 EXR の全画素が元の値と一致しました。
ゼロバウンスの対照画像との差から、ガラス・金属・床に間接光または反射・屈折が寄与することも確認しました。</p>
{frames('astra','Astra')}{frames('cycles','Cycles')}
<p>このシーンでは Astra に明るい点が多く残ります。画面の外周 1 ピクセルを除き、
線形輝度が 1 を超え、かつ周辺 3 × 3 画素の中央値の 5 倍を超える画素を数えました。
この判定には通常のハイライトも含まれます。3 枚の画素値の差は motion.json に記録しました。
ここでは高サンプル参照との速度比較をしていません。</p></article>
<article><h2>OpenGL 計算シェーダーの検証</h2>
<section><figure><img src="{embedded('gl.png')}" alt="OpenGL の画像"><figcaption>OpenGL 4.3 compute · {gl['samples']} spp</figcaption></figure>
<div style="grid-column:span 2"><p><b>{escape(backend)}</b></p>
<p>実行先は CPU です。同じカメラのシーンを描画し、Cycles 128 spp の参照画像に対して線形 RGB RMSE
{linear_gl['rgb_rmse']:.5f}、輝度 SSIM {linear_gl['y_ssim']:.5f} を記録しました。
単発の動作試験で、速度比較から除外しました。GL ではすべての光源の影を計算します。</p>
<p>Windows DLL はクロスビルドと静的検査までです。Windows 実機、物理 GPU、OptiX での比較は未検証です。
OptiX と DLSS の描画処理は実装していません。フレーム生成や代替の拡大処理は使っていません。</p></div></section></article>
<article><h2>仕上がりの例</h2>
<p>同じシーンを 1280 × 800 px、{preview['samples']} spp、CPU 4 スレッド、すべての光源の影を計算する設定で描画。
処理時間は {preview['seconds']:.2f} 秒でした。この画像は速度の比較対象には含めていません。</p>
<img style="border-radius:12px" src="{embedded('preview.png')}" alt="Astra カメラ作例">
<p>この版は Principled BSDF の一部、UV 画像、理想屈折、矩形光源などを扱います。
全ノード、ボリューム、毛髪、被写界深度、モーションブラーには対応していません。</p></article>"""
source = (folder/'comparison.html').read_text(encoding='utf8')
source = source.replace('font:16px/1.65 system-ui,sans-serif','font:16px/1.65 system-ui,"Noto Sans CJK JP",sans-serif')
source = source.replace('</style>', '@media(max-width:760px){section div{grid-column:auto!important}}\n</style>')
source = source.replace('</main>', extra+'</main>')
(folder/'Astra6.3-Ultra-Report.html').write_text(source, encoding='utf8')
