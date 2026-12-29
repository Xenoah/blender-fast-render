# Vulkan レイ照会による描画

## デバイスの選択

レンダープロパティで blender-fast-render を選び、**Vulkan · Ray Query** または **NVIDIA RTX · Vulkan** を選んで **Check device** を押します。検出結果にはデバイスと API 版が表示されます。CPU ソフトウェア実装の場合は Software CPU と表示します。通常の Vulkan は対応するディスクリート GPU、内蔵 GPU、その他、CPU の順に優先します。RTX モードには[追加条件](NVIDIA.md)があります。UUID で描画先を再照合します。準備完了は機能検査の結果で、個々のシーンのメモリー確保やドライバー動作までは保証しません。

- Vulkan 1.2 以上のローダーとデバイス、計算キュー、`VK_KHR_acceleration_structure`、`VK_KHR_ray_query`、`VK_KHR_deferred_host_operations`、有効化可能な rayQuery・accelerationStructure・bufferDeviceAddress が必要です。ローダーは使用時だけ読み込みます。
- 7 個のストレージバッファーと 1 個の加速構造を同じ計算ステージから参照します。頂点は R32G32B32_SFLOAT です。各バッファーの上限やプリミティブ数はデバイス固有です。今回の Mesa の 128 MiB 制限では三角形は最大 1,398,101 枚、テクスチャは最大 8,388,608 画素で、空きメモリーによってはこれより小さくなります。
- 必要な機能やメモリーが不足する場合は停止します。**Allow CPU fallback** がオンなら警告して CPU で再試行します。性能を測る際はオフにしてください。ドライバーのリセットや OS のメモリー不足でプロセスが終了する場合は復旧できません。

## データの流れ

1. CPU と OpenGL と同じ評価済みワールド座標、法線、材質、光源、UV とテクスチャを使います。Rust は公式 Vulkan レジストリに従って生成されたコミュニティ製バインディング [ash 0.38](https://docs.rs/ash/0.38.0+1.3.281/ash/) で Vulkan を呼びます。[レジストリ](https://github.com/KhronosGroup/Vulkan-Docs/blob/main/xml/vk.xml) ／ [バッファーデバイスアドレス](https://docs.vulkan.org/guide/latest/buffer_device_address.html)
2. 転送先の三角形と索引から BLAS を構築し、恒等行列の一つのインスタンスを持つ TLAS を作ります。転送、BLAS、TLAS、計算シェーダーの間でメモリー依存を明示します。[加速構造](https://docs.vulkan.org/tutorial/latest/courses/18_Ray_tracing/02_Acceleration_structures.html)
3. GLSL から生成しライブラリに組み込んだ SPIR-V が、カメラ、影、二次光線を投げて最短交差や遮蔽を問い合わせます。計算パイプライン内でレイ照会を使うため、独立したレイトレーシングパイプラインとシェーダー結合テーブルは使用しません。[Khronos サンプル](https://docs.vulkan.org/samples/latest/samples/extensions/ray_queries/README.html) ／ [シェーダー仕様](SHADER.md)
4. GPU は 128×128、CPU 実装は 64×64 のタイルを使い、光源数とバウンス数に応じて 1〜16 spp ずつ積算します。タイル完了後の 1 回だけステージング領域へ結果を転送します。フェンスの完了を待つ間も中断をポーリングし、実行中のバッチが完了してから破棄します。ビルドやドライバーが停止している間は中断に時間がかかります。
5. Rust は線形 RGBA を正規化し、必要に応じて深度と動きも返します。Python が Blender の Combined へ書き込みます。GPU 上の出力領域はタイル単位ですが、ホストには全画素分の中間バッファーが必要です。フレームをまたいだ加速構造の再利用、メッシュ単位のインスタンス共有、転送と計算の並列化は今後の課題です。

## 実行検証

ソース版のルートでライブラリをビルドして配置した後に実行します。検証レイヤーは任意です。実機比較と Mesa 単独の計測は [測定手順](VK_BENCH.md) にあります。

```sh
python3 scripts/compile_shader.py --verify
python3 tests/test_vk.py
VK_INSTANCE_LAYERS=VK_LAYER_KHRONOS_validation VK_LAYER_ENABLES=VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION_EXT blender -b --factory-startup -t 4 --python-exit-code 1 -P tests/test_vk.py
blender -b astra_camera.blend -t 4 --addons blender_fast_render -E ASTRA_ULTRA --python-exit-code 1 --python-expr 'import bpy; s=bpy.context.scene; s.astra.device="VULKAN"; s.astra.fallback=False; s.astra.samples=8; s.render.resolution_percentage=30' -o //frame- -f 1
```

`tests/test_vk.py` は Blender に同梱された NumPy または外部 Python の NumPy を使います。OpenGL が利用できる場合は比較も行います。上記の作例ファイルは測定データ ZIP のルートにあります。RTX のみを許可するには VULKAN を RTX に置き換えます。
