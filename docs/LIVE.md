# 1.0.0　ひつじの色とライブプレビュー

## 操作

古いアドオンを無効にして Blender を終了します。再起動後に新しい配布 ZIP を「ディスクからインストール」で上書きし、有効にします。特に Windows は古い DLL を読み込み中に置き換えられません。この版の Python と DLL または共有ライブラリを組み合わせてください。

1. 対象ファイルを開き、レンダーエンジンを blender-fast-render、Device を CPU、Color Source を Material にします。
2. 3D ビューで Z → レンダー（Rendered）を選びます。レンダープロパティの Live Preview · CPU ボタンでも現在の画面で最も大きな 3D ビューが切り替わります。隣のマテリアルプレビューは Blender の別の表示モードです。
3. 視点を回転、移動、拡大して確認し、テンキーの 0 でカメラに切り替えます。自由視点ではカメラがなくても表示できます。終了は Z → ソリッドです。
4. プレビューが重ければ Preview Size を 320 に、Preview Samples を 4 に下げます。プレビューの反射を最終描画に合わせる場合は Preview Bounces と Max Bounces をそろえてください。F12 の描画は別設定です。

## 計算範囲

6.3.3 は複数のシェーダーを接続した材質を定数に置き換えることがあり、オブジェクトごとの色と発光を失っていました。1.0.0 はグループの入出力と Add Shader、Mix Shader の対応する枝をたどります。CPU の F12 とプレビューは、対応する視線依存の色、法線、視点、カメラ深度、市松模様、Color Ramp の一部、Light Path の Is Camera Ray、背景の色を光線ごとに計算します。対応する拡散材質で余分な鏡面反射を抑え、グラデーション背景の拡散レイ可視性も参照します。式は 1 本あたり 96 命令までです。全てのノード、シェーダー混合や Cycles の散乱モデルは再現できません。GPU の F12 では視線依存の色が近似になるため、該当ノードを検出すると警告を出します。

プレビューは最終描画デバイスにかかわらず CPU で計算し、Blender の GPU API で画像を表示します。各ビューポートで Rust スレッドがシーンと BVH を保持します。視点操作中の長辺は最大 224 ピクセルです。操作が止まると指定サイズで 1 サンプルから計算します。カメラ行列だけの変更は BVH を作り直しません。シーンやフレームの変更によるデータ取り込みは Blender 側で行います。複雑なシーンの読み込みや BVH 作成中の終了に待ち時間があり、一定の FPS やタイムラインの等速再生は保証しません。複数のビューではビューごとのメモリーと CPU が必要です。標準の sRGB 表示を基準に露出とガンマを近似します。AgX、Look、カスタム OCIO、コンポジターやビューポート用モディファイアの違いで最終画像と見え方が異なる場合があります。

## 試験方法

ソース ZIP のルートで、テスト専用の新しい Blender 設定を使います。以下の UI テストはタイマーで操作し、最後に保存せずに Blender を終了します。通常の作業セッションでは実行しないでください。元の作例、音源、Blender 本体は付属しません。パスは実際のファイルに置き換えてください。

```bash
blender -b --factory-startup -t 4 --python-exit-code 1 -P tests/install.py -- dist/blender-fast-render-1.0.0-Blender-x64.zip
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/test_color_groups.py -- /tmp/groups --gpu
blender --factory-startup --disable-autoexec -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/test_viewport.py -- /tmp/viewport
python3 tests/test_viewport.py --check /tmp/viewport
scene=/path/to/Hitsuji-No-Otoshimono.blend
blender --factory-startup --disable-autoexec -t 4 --addons blender_fast_render "$scene" --python-exit-code 1 -P tests/test_hitsuji_view.py -- /tmp/sheep
python3 tests/test_hitsuji_view.py --check /tmp/sheep
for mode in new cycles reference; do
    blender -b --disable-autoexec "$scene" -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/test_hitsujiscene.py -- /tmp/proof "$mode"
done
```

Linux の専用 Xvfb 画面ではスクリーンショットが黒くなる環境があります。単一ウィンドウだけを表示した隔離環境に限り、UI テストの出力先引数の後ろに `--xvfb-capture` を付けると ImageMagick の import で当該領域を記録します。通常はこの指定は不要です。テストでは実画面の色と Rust の出力の両方を確認します。

174 フレームを 960 × 720、4 スレッド、16 サンプル、最大 3 バウンスで描きます。初回を別計測し、続く 3 回は中央値を記録します。全画素の計算時間を測るため Incremental CPU はオフです。Cycles の適応サンプリングとデノイズもオフです。別の 64 サンプルの Cycles CPU を参照画像とし、32 ビット浮動小数点の線形 EXR で比較します。旧版の白色再現は 6.3.3 の専用環境でモード old を使います。
