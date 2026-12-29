# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the offline comparison from measured output. No external images or scripts."""
import base64
import json
from pathlib import Path
import sys

root, report = map(Path, sys.argv[1:3])
def read(path):
    return json.loads((root/path).read_text(encoding='utf8'))


def source(path):
    return 'data:image/png;base64,'+base64.b64encode((root/path).read_bytes()).decode('ascii')


def figure(path, label):
    return f'<figure><img src="{source(path)}" alt="{label}"><figcaption>{label}</figcaption></figure>'


def seconds(t):
    return f'{t:.2f} 秒'


def rate(x):
    return f'{x:.2f}%'


comparison = read('proof/comparison.json')
rows = comparison['rows']
data = read('sheep/hitsuji-view.json')
assert data['status']=='passed'
assert all(read(f'ui{v}/viewport.json')['status']=='passed' for v in (43,51))
live, moved = data['records']
q = ''
t = ''
for mode, name in (('old','6.3.3'), ('new','6.3.4'), ('cycles','Cycles')):
    r = rows[mode]
    q += f"""<tr><th>{name}</th><td>{rate(r['clipped_white_pct'])}</td>
<td>{rate(r['colorful_pct'])}</td><td>{r['rgb_rmse']:.5f}</td>
<td>{r['rgb_psnr_db']:.2f}</td><td>{r['y_ssim']:.4f}</td></tr>"""
    if mode!='old':
        samples = ' / '.join(f'{v:.2f}' for v in r['warm_full_seconds'])
        t += f"""<tr><th>{name}</th><td>{seconds(r['seconds'])}</td>
<td>{samples}</td><td>{seconds(r['warm_full_median'])}</td></tr>"""
delta = comparison['reduction_pct_vs_cycles']
html = f'''<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>blender-fast-render 6.3.4　ひつじの色とプレビュー</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f3f4f8;color:#162137;font:16px/1.85 system-ui,sans-serif}}
main{{width:min(1100px,93%);margin:auto}}header,footer{{display:flex;justify-content:space-between;gap:1rem;flex-wrap:wrap;padding:24px 0;border-bottom:1px solid #c9cddc}}
strong,header{{color:#2835a7}}h1,h2{{line-height:1.4;letter-spacing:.02em}}h1{{font-size:clamp(24px,4vw,43px);margin-top:1.5em}}
h2{{font-size:24px;margin-top:2em}}p{{max-width:58em}}figure{{margin:0;background:white;overflow:hidden;border-radius:12px}}
img{{display:block;width:100%;height:auto}}figcaption{{font-weight:600;padding:.7em 1em}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:1em}}.wide{{overflow-x:auto}}
table{{background:white;border-collapse:collapse;text-align:right;white-space:nowrap;width:100%;font-variant-numeric:tabular-nums}}
td,th{{padding:.6em .85em;border-bottom:1px solid #d9dce7}}thead{{color:white;background:#202c4b}}
th:first-child{{text-align:left}}tbody tr:hover{{background:#f6f5ff}}
footer{{margin:3em 0 2em;color:#485470;border-top:1px solid #c9cddc;border-bottom:none}}
small{{font-size:14px;color:#455272}}@media(max-width:680px){{.grid{{grid-template-columns:1fr}}}}
</style><main><header><b>blender-fast-render　6.3.4</b><span>Blender 5.1.0　/　Linux x86-64　/　CPU</span></header>
<h1>「ひつじの おとしもの」174 フレーム</h1>
<p>旧版でほぼ白くなっていた材質を修正しました。オブジェクトごとの色を読み、法線や視線で変わる発光と拡散色を別々に計算します。背景のグラデーションと、床の市松模様にも対応しました。下の画像は同じ .blend、同じカメラの実出力です。</p>
{figure('proof/new.png','6.3.4　CPU / Material　960 × 720　16 サンプル　3 バウンス')}
<div class="grid" style="margin-top:1em">{figure('proof/old.png','6.3.3　旧版での再現')}{figure('proof/cycles.png','Cycles CPU　16 サンプル')}</div>
<h2>操作しながら確認する</h2>
<p>レンダープロパティで <strong>Live Preview · CPU</strong> を押すか、3D ビューで <strong>Z → レンダー</strong> を選びます。F12 の設定とプレビューの設定は独立しています。動かすと長辺最大 224 ピクセルで表示し、止めると指定のサイズで描き込みます。</p>
{figure('sheep/hitsuji.png','Blender 5.1.0 の 3D ビュー　カメラ表示の実画面')}
<p>長辺 640 ピクセル、4 サンプル、3 バウンスで測りました。初回の画像更新まで <strong>{seconds(live['first_seconds'])}</strong>、4 サンプルまで {seconds(live['seconds'])} でした。ズーム後はシーンデータを再転送せず、最初の更新まで <strong>{seconds(moved['first_seconds'])}</strong>、4 サンプルまで {seconds(moved['seconds'])} でした。</p>
<small>各操作は 1 回の計測です。Blender のタイマーで新しい結果を検出するまでの時間で、FPS やアニメーションの等速再生を保証する値ではありません。専用の Xvfb と Mesa llvmpipe で表示を検査しました。シーンを変更すると再変換の時間が必要です。</small>
<h2>線形 EXR での比較</h2>
<div class="wide"><table><thead><tr><th>CPU</th><th>白飽和</th><th>色差あり</th><th>RGB RMSE</th><th>PSNR (dB)</th><th>輝度 SSIM</th></tr></thead><tbody>{q}</tbody></table></div>
<p>白飽和は線形 RGB の全成分が 1 以上の画素、色差ありは各成分を 0〜1 に収めた後の最大値と最小値の差が 0.08 を超えた画素の割合です。白い物体も飽和画素に含まれます。</p>
<p>誤差指標は別途描いた Cycles CPU 64 サンプルを基準に、32 ビット浮動小数点の RGB をクリップせず計算しました。PSNR のピーク値は 1 です。輝度 SSIM の窓は 11 × 11 です。この作例での近さを示し、他のマテリアルや全シーンでの一致は未確認です。</p>
<h2>全画素を計算した時間</h2>
<div class="wide"><table><thead><tr><th>CPU</th><th>初回</th><th>続く 3 回（秒）</th><th>中央値</th></tr></thead><tbody>{t}</tbody></table></div>
<p>Cycles 16 サンプル比で初回は {rate(delta['cold'])}、続く 3 回の中央値は <strong>{rate(delta['warm'])}</strong> の短縮でした。97% 短縮には届いていません。旧版の初回は {seconds(rows['old']['seconds'])} ですが、材質を正しく計算できていませんでした。</p>
<small>AMD EPYC 9V74、CPU 割り当て 4 コア相当、4 スレッド、289,034 三角形。どちらも 16 サンプル、最大 3 バウンス。Incremental CPU、適応サンプリング、デノイズはオフ。Blender の render オペレーターを計測し、シーン変換から結果の受け渡しを含め、起動とファイル保存を除きました。形状の再利用は有効です。</small>
<h2>検証範囲</h2>
<p>Linux の Blender 4.3.2 と 5.1.0 で ZIP 導入、色変更、拡大、移動、平行投影、連続操作、表示の再開を確認しました。プレビューは CPU 専用で、Standard 以外の色管理やコンポジットは F12 と異なる場合があります。Windows は DLL のクロスビルドと静的検査までです。物理 GPU と DLSS の実行は未検証です。視線に依存する色の再現には CPU と Material を選びます。</p>
<footer><span>blender-fast-render　/　6.3.4</span><span>測定方法はソースの docs/LIVE.md に記載</span></footer></main></html>'''
report.write_text(html, encoding='utf8')
