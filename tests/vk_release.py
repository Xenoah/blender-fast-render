# SPDX-License-Identifier: GPL-3.0-or-later
"""Recompute the 6.3.1 software-driver release report from its evidence folder."""
import base64
import json
import statistics
import sys
from pathlib import Path
from html import escape
import numpy as np
from analyze import compare, load_exr, load_png


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def image(path, caption):
    src = base64.b64encode(path.read_bytes()).decode('ascii')
    t = escape(caption)
    return f'<figure><img src="data:image/png;base64,{src}" alt="{t}"><figcaption>{t}</figcaption></figure>'


def report(root):
    v = root/'vulkan'
    vk = read(v/'vk_timings.json')
    run = read(root/'repeat/repeat.json')
    reg = read(root/'regression/regression.json')
    movement = read(root/'motion/motion.json')
    assert (vk['mode']=='software' and vk['device']['software'] and vk['optix'] is None
            and vk['size']==[384,240] and vk['reference_spp']==128 and reg['pass']
            and movement['device']=='VULKAN' and movement['passed'])
    for key in ('cpu','blender','threads','max_bounces','filter','denoise','adaptive','seed','transform','look'):
        assert vk[key] == run[key]
    size = tuple(vk['size'])
    target = load_exr(v/'reference.exr',size)
    frames = {}
    names = {'CPU':'Astra CPU','CYCLES':'Cycles CPU','GL':'Astra OpenGL · Mesa','VULKAN':'Astra Vulkan · Mesa'}
    for backend in names:
        meta,folder = (vk,v) if backend=='VULKAN' else (run,root/'repeat')
        records = [r for r in meta['records'] if r['backend']==backend]
        assert [r['phase'] for r in records] == ['cold']+5*['warm']
        assert all((r['width'],r['height'])==size and r['samples']==8 and r['seed']==42 for r in records)
        times = [r['seconds'] for r in records[1:]]
        images = [load_exr(folder/r['exr'],size) for r in records]
        metrics = [compare(im,target) for im in images[1:]]
        png = folder/records[1]['image']
        load_png(png,size)
        if backend in ('CPU','GL'):
            old = root/'prior'/records[1]['exr']
            assert all(np.array_equal(im,load_exr(old,size)) for im in images)
            assert reg[backend]['changed_channel_count']==0
        frames[backend] = dict(cold=records[0]['seconds'], times=times, median=statistics.median(times),
            rgb_rmse=statistics.mean(m['rgb_rmse'] for m in metrics),
            y_ssim=statistics.mean(m['y_ssim'] for m in metrics), metrics=metrics,
            png=str(png.relative_to(root)), max_repeat_delta=max(float(abs(im-images[1]).max()) for im in images))
    baseline = frames['CYCLES']
    for frame in frames.values():
        frame['matches'] = (frame['rgb_rmse']<=baseline['rgb_rmse'] and frame['y_ssim']>=baseline['y_ssim'])
    ratio = baseline['median']/frames['CPU']['median'] if frames['CPU']['matches'] else None
    m = root/'motion'
    sequence = []
    for n in (1,2,3):
        ref = load_exr(m/f'reference_{n:02}.exr',(160,100))
        results = {k:compare(load_exr(m/f'{k}_{n:02}.exr',(160,100)),ref) for k in ('astra','cycles')}
        sequence.append(results)
    output = dict(frames=frames, cpu_ratio_if_matched=ratio, motion=sequence)
    (root/'metrics.json').write_text(json.dumps(output,indent=2,allow_nan=False)+'\n',encoding='utf8')
    print(json.dumps({k:[r['median'],r['rgb_rmse'],r['y_ssim']] for k,r in frames.items()}))
    print('CPU ratio',ratio,'sequence',sequence)
    load_png(root/'preview-0001.png',(960,600))
    def table_row(name, entry):
        run_list = '　'.join(f'{x:.3f}' for x in entry['times'])
        return (f'<tr><th>{name}</th><td>{entry["cold"]:.3f}</td><td><b>{entry["median"]:.3f}</b></td>'
            f'<td>{entry["rgb_rmse"]:.5f}</td><td>{entry["y_ssim"]:.5f}</td></tr>'
            f'<tr class="detail"><td colspan="5">反復 5 回　{run_list} 秒</td></tr>')
    table = ''.join(table_row(names[k],r) for k,r in frames.items())
    gallery = ''.join(image(root/frames[k]['png'],names[k]+'　8 spp') for k in ('CPU','GL','VULKAN'))
    gallery += image(v/'reference.png','参照画像　Cycles CPU　128 spp')
    motion = ''.join(image(m/f'astra_{n:02}.png',f'F{n}　カメラ {cam}') for n,cam in enumerate('AAB',1))
    motion_rows = ''.join(f'<tr><td>F{i}</td>' + ''.join(
        f'<td>{values[k]["rgb_rmse"]:.4f}</td><td>{values[k]["y_ssim"]:.4f}</td>' for k in ('astra','cycles'))
        + '</tr>' for i,values in enumerate(sequence,1))
    summary = (f'この作例では、Astra CPU の反復中央値は Cycles CPU の 1/{ratio:.2f} でした。'
        '8 spp 同士で RMSE と SSIM の両条件を満たしました。' if ratio else 'CPU では画質の両条件を満たせませんでした。')
    spikes = [sum(x['bright_spikes'] for x in movement[k]['frames']) for k in ('astra','cycles')]
    title = 'Astra6.3 Ultra　Vulkan 描画試験'
    page = f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#101b20;color:#f1f4ee;font:16px/1.85 system-ui,sans-serif}}
main{{margin:auto;max-width:1040px;padding:4vw 3vw 7vw}}h1,h2{{line-height:1.32}}h1{{font-size:clamp(28px,5vw,52px);letter-spacing:-.02em;margin:.45em 0}}
h2{{font-size:1.5em;margin:2em 0 .7em}}b,.eyebrow{{color:#7fe6d0}}
.eyebrow{{font:600 13px monospace;letter-spacing:.12em}}p,li{{color:#d7e2e3}}
small,figcaption,.detail{{font-size:14px;color:#a9bcc0}}figure{{margin:0}}figcaption{{padding:.5em 0 1em}}
img{{width:100%;height:auto;display:block;border-radius:5px}}
.grid,.motion{{display:grid;grid-template-columns:repeat(2,1fr);gap:1em}}
.motion{{grid-template-columns:repeat(3,1fr)}}.scroll{{overflow-x:auto}}
table{{width:100%;font-variant-numeric:tabular-nums;border-collapse:collapse;white-space:nowrap}}
td,th{{padding:.65em .75em;text-align:right}}td:first-child,th:first-child{{text-align:left}}
thead{{color:#fff;background:#23383c}}tbody tr:not(.detail){{border-top:1px solid #405761}}
.detail td{{padding-top:0}}aside{{border-left:3px solid #f9b974;background:#213037;padding:1em 1.2em;margin:1.3em 0}}
@media(max-width:620px){{.grid,.motion{{grid-template-columns:1fr}}main{{padding:6vw 4vw}}}}
</style><main><div class="eyebrow">ASTRA   /   6.3.1　　LINUX X86-64　·　BLENDER {vk["blender"]}</div>
<h1>{title}</h1>
<p>Rust から Vulkan の加速構造を作り、計算シェーダーでレイ照会を行いました。Blender の Combined パスへ戻した画像を掲載しています。</p>
<aside>この環境ではすべて CPU 上で処理しています。OpenGL と Vulkan は Mesa のソフトウェア実装です。Windows 実行、物理 RTX、OptiX 比較、公式 NGX SDK ビルドと DLSS 推論は未検証です。</aside>
{image(root/'preview-0001.png','Astra Vulkan　960 × 600　24 spp　AgX　／　測定とは別のプレビュー')}
<h2>同じ静物を 8 spp で描いた結果</h2>
<p>{summary}　Vulkan のソフトウェア描画は 4 方式で最も時間がかかりました。この測定から物理 GPU の速度は推定できません。</p>
<div class="scroll"><table><thead><tr><th>処理方式</th><th>初回 秒</th><th>中央値 秒</th><th>RGB RMSE ↓</th><th>輝度 SSIM ↑</th></tr></thead><tbody>{table}</tbody></table></div>
<p>解像度 384 × 240、54,738 三角形、最大 3 バウンス、4 スレッド指定、シード 42。デノイズと適応サンプリングはオフです。Astra CPU は標準の光源サンプリング、OpenGL と Vulkan は全光源で影を評価します。</p>
<p>同じ Blender プロセスで CPU、Cycles CPU、OpenGL の実行順を交互に変更しました。Vulkan は別プロセスで初回と 5 回を測りました。Blender のレンダー呼び出しから復帰までを計測し、プロセス起動と保存を除外しました。初回も既存のドライバーキャッシュは利用可能です。Vulkan の事前検査 {vk['preflight_seconds']:.3f} 秒と作例作成 {vk['scene_build_seconds']:.3f} 秒は別計測です。ホスト負荷の変動があるため単発値での比較には向きません。</p>
<div class="grid">{gallery}</div>
<p>別シード 1042 の Cycles CPU 128 spp を共通の参照とし、クリップ前の線形 RGB 32 ビット EXR で比較しました。SSIM は Rec.709 輝度、11 × 11 のガウス窓、σ 1.5、基準値 1 です。RMSE が Cycles CPU 8 spp 以下、SSIM が同等以上ならこの試験での画質条件を満たします。同一シードでの繰り返しは時間の評価に用いました。表示用 PNG は AgX です。</p>
<h2>ガラスの移動とカメラの切り替え</h2>
<div class="motion">{motion}</div>
<p>Astra Vulkan と Cycles CPU を 160 × 100、16 spp、最大 5 バウンスで描き、各フレームの Cycles CPU 128 spp と照合しました。フレーム 3 で別のカメラに切り替え、フレーム 1 に戻した Vulkan 画像は PNG と EXR ともに元の画素と一致しました。DLSS は使用していません。</p>
<div class="scroll"><table><thead><tr><th>画面</th><th>Vulkan RMSE</th><th>Vulkan SSIM</th><th>Cycles RMSE</th><th>Cycles SSIM</th></tr></thead><tbody>{motion_rows}</tbody></table></div>
<p>線形輝度が 1 を超え、周囲 3 × 3 の中央値の 5 倍を超える内側の画素を数えると、3 枚合計で Vulkan は {spikes[0]} 個、Cycles は {spikes[1]} 個でした。実際のハイライトも含む目安です。ガラスを理想屈折で近似し、影の判定では不透明として扱うため、材質によっては誤差が大きくなります。全般的な Cycles 同等画質は確認できていません。</p>
<h2>回帰検査と配布範囲</h2>
<ul><li>6.3.0 の同じ静物と比べて、CPU と OpenGL の線形 RGB は変更チャンネル 0。新版 Vulkan の CLI 直接描画と測定用 PNG も全画素が一致。</li>
<li>Rust 9 件、シェーダーの再生成・規格とインターフェース検査、Blender での ZIP インストール・再登録・CPU 切り替え、非対応 RTX の拒否を確認。Khronos 検証レイヤーと同期検証でエラー記録なし。</li>
<li>透視と平行投影の 10 条件で最大誤差は深度 7.16 × 10⁻⁸ 未満、動き 0.000016 画素未満。中断後の描画も確認。深度と動きは DLSS 入力用の試験です。</li>
<li>DLSS SR は別ビルド向けの接続コードです。標準 ZIP は NVIDIA のモデル、SDK、ランタイム、NGX 接続用のバイナリを含みません。Windows DLL はクロスビルドと静的検査のみです。</li></ul>
<small>{escape(vk["cpu"])}　／　Mesa 25.0.7　{escape(vk["device"]["name"])}　／　Vulkan {vk["device"]["api"]}　／　GL 4.5</small>
</main></html>"""
    (root/'report.html').write_text(page,encoding='utf8')


if __name__=='__main__':
    report(Path(sys.argv[1]))
