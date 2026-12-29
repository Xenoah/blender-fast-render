# blender-fast-render の Vulkan 計算シェーダー

`native/shaders/ray.comp` は GLSL 4.60 と `GL_EXT_ray_query` を使い、カメラからの光線、間接光、シャドウレイを Vulkan の加速構造に問い合わせます。配布用モジュール `native/shaders/ray.spv` のターゲットは Vulkan 1.2、SPIR-V 1.5 です。実行には対応デバイスと、ホスト側で有効にしたレイクエリおよび加速構造の機能が必要です。GPU の型番やハードウェアによる加速の有無は SPIR-V の検証では判断できません。[Khronos の VK_KHR_ray_query 仕様](https://docs.vulkan.org/refpages/latest/refpages/source/VK_KHR_ray_query.html) ／ [Vulkan レイトレーシングの構成](https://docs.vulkan.org/guide/latest/extensions/ray_tracing.html)

## 再生成と検証

レンダラーの利用者はシェーダーを再生成する必要はありません。開発時は Python 3 と shaderc、SPIRV-Tools を使用します。リポジトリのルートから実行します。

```sh
python3 scripts/compile_shader.py
python3 scripts/compile_shader.py --verify
python3 scripts/compile_shader.py --check
python3 scripts/compile_shader.py --self-test
```

- **引数なし** で GLSL を生成し、最適化を有効にしてコンパイルします。検証を通過したときだけ `ray.comp` と `ray.spv` を書き出します。ホストに組み込む際はその後にネイティブライブラリもビルドし直します。
- **`--verify`** は GLSL が生成元と一致するか確認し、既存 SPIR-V の規格とホストとのインターフェースを検証します。再コンパイルは行いません。
- **`--check`** はメモリー上で再ビルドし、保存済みの両ファイルと比較します。コンパイラーの版が異なると、動作が同じでもバイナリが一致しない場合があります。
- **`--self-test`** はバインディング、ワークグループサイズ、配列のストライドをそれぞれ意図的に変更した 3 種類のモジュールを生成し、規格上は有効でもホストと合わないモジュールを拒否できることを検査します。ファイルは更新しません。

Debian 13 では `libshaderc1 2025.2-1` の C API と、同ライブラリから呼び出せる SPIRV-Tools の `spvValidateBinary` を使って検証しました。上記 4 コマンドの結果はすべて正常で、出力は 37,300 バイトでした。別途、末尾の命令を取り除いたモジュールを規格検証で拒否することも確認しました。コンパイラー共有ライブラリが見つからない場合は PATH 上の `glslc` を、検証 API がない場合は `spirv-val` を使用します。今回この外部コマンド経由のビルドと Windows でのビルドは未検証です。[shaderc のコンパイルオプション](https://github.com/google/shaderc/blob/main/glslc/README.asciidoc) ／ [SPIRV-Tools の C API](https://github.com/KhronosGroup/SPIRV-Tools/blob/main/include/spirv-tools/libspirv.h)

Astra のシェーダーと生成スクリプトには GPL-3.0-or-later を適用しています。ビルドに使う shaderc と SPIRV-Tools は同梱しません。[shaderc のライセンス](https://github.com/google/shaderc/blob/main/LICENSE) ／ [SPIRV-Tools のライセンス](https://github.com/KhronosGroup/SPIRV-Tools/blob/main/LICENSE)

## ソースの保守

`scripts/compile_shader.py` は `blender_fast_render/pathtrace.comp` からサンプリング、材質、照明、テクスチャ、パストレーシングの処理を取り出します。Vulkan では三角形を元の順序で参照し、交差判定には `rayQueryInitializeEXT` と `rayQueryProceedEXT` を使います。影の有無だけを調べる場合は最初の交差で終了し、通常の光線には最も近い三角形の番号、距離、重心座標を返します。透過材質もまず面に当て、積分処理で反射または屈折を選択します。全光源を直接評価します。[GLSL_EXT_ray_query の仕様](https://github.com/KhronosGroup/GLSL/blob/main/extensions/ext/GLSL_EXT_ray_query.txt)

共通の描画処理を変更する場合は OpenGL のソースを、Vulkan 固有のデータ配置や交差処理を変更する場合は生成スクリプトを編集します。生成済みの `ray.comp` を直接編集すると次のビルドで変更が消えます。

## ホストとのデータ配置

エントリーポイントは `main`、ワークグループは 8×8×1 です。セット 0 のバインディングは次のとおりです。スカラーはすべて 32 ビット、ストレージバッファーは `std430` です。

| 番号 | 内容 | 配置 |
|---:|---|---|
| 0 | トップレベル加速構造（TLAS） | ワールド座標の三角形を 1 ジオメトリにまとめた BLAS を恒等変換で配置 |
| 1 | 三角形 | 1 枚 24 float。頂点座標 9、頂点法線 9、材質番号 1、予約 5 |
| 2 | 材質 | 1 件 12 float。ベースカラーまたは画像オフセット、金属度、発光、粗さ、屈折率、透過、画像幅と高さ |
| 3 | 光源 | 1 件 16 float。位置または方向、種別、放射量、矩形の 2 軸 |
| 4 | UV | 三角形ごとに 6 float。UV が不要ならダミー領域 |
| 5 | 画像 | 1 テクセルにつき線形 RGBA の 4 float。画像の先頭は下端の行 |
| 6 | カメラと履歴 | 現在のカメラ 24 float、前回 24 float、前回の三角形 1 枚あたり 9 float の座標 |
| 7 | 出力 | タイル内の 1 画素につき RGBA の積算値、深度、動き X、動き Y、予約 0 の計 8 float |

空シーンでも各記述子に有効なオブジェクトが必要です。三角形数が 0 のときは問い合わせを行いません。材質、UV、画像、頂点の参照先と各デバイスのストレージバッファー上限はホストで検査します。画像は単一のストレージバッファーを使用し、128 MiB の場合は 8,388,608 テクセルまでです。

プッシュ定数は 64 バイトです。

| バイト位置 | 型 | 順序 |
|---:|---|---|
| 0 | ivec4 | 左端 X、下端 Y、タイル幅、高さ |
| 16 | ivec4 | 開始サンプル番号、今回のサンプル数、最大バウンス数、シード |
| 32 | ivec4 | 入力幅、入力高さ、光源数、三角形数 |
| 48 | vec4 | 左上原点のジッター X と Y、履歴モード、予約 |

タイルを下から上へ格納します。初回バッチで出力を初期化し、同じタイルの次のバッチでは既存の積算値を読みます。ホスト側で書き込みから読み出しへの同期を行い、全バッチ完了後に RGBA のみを総サンプル数で割ります。

## 時間方向の入力

- モード 0 は通常のカメラサンプリングです。モード 1 は履歴リセット、モード 2 は前回の状態を使う設定です。モード 1 と 2 では同じフレーム内で画素中心からのジッターを固定します。格納方向に合わせ、カメラへの適用時だけ Y の符号を反転します。
- 深度と動きは初回バッチでジッターなしの画素中心から別の光線を飛ばして求めます。深度は通常のクリップ空間で手前が 0、奥が 1 です。背景は深度 1、動き 0 とします。
- 履歴がある場合は前回の同じ三角形を現在の重心座標で補間し、前回のカメラに投影します。動きは「前回の位置 − 現在の位置」で、左上を原点とする入力画素単位です。対応する三角形や頂点順、解像度が維持できないときは、ホストで履歴をリセットします。反射像や屈折像の動きは推定しません。
- このシェーダーは時間方向の入力を生成します。DLSS の推論や対応確認、利用許諾は別途必要です。シェーダーの検証結果から NVIDIA GPU や DLSS の動作を判断することはできません。
