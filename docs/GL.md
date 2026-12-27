# Astra6.3 Ultra の OpenGL バックエンド

OpenGL 4.3 の計算シェーダーで三角形の交差判定、影、直接照明、間接光、画素の積算を行います。シーン変換と BVH の構築には CPU を使います。計算シェーダーの実行先は OpenGL ドライバーが決めます。コンソールの `Astra OpenGL` 行に実装名とバージョンが出ます。[Khronos の計算シェーダー仕様解説](https://wikis.khronos.org/opengl/GLAPI/glDispatchCompute)

## 動作条件と診断

- **Linux x86-64** では `libEGL.so.1` と OpenGL 4.3 core のドライバーが必要です。EGL のデバイス列挙が利用できる場合は、ソフトウェアと申告されたデバイスを後回しにして試します。Mesa のサーフェスレス環境と既定のディスプレイも候補に含めます。1×1 の Pbuffer を作って動作するため、EGL ドライバーが対応していれば画面を接続せずに実行できます。[Khronos の EGL デバイス拡張](https://registry.khronos.org/EGL/extensions/EXT/EGL_EXT_platform_device.txt)
- **Windows x64** では非表示のウィンドウを作成し、WGL で OpenGL 4.3 core を要求します。GPU メーカーの対応ドライバーが必要です。Windows 実機での動作は未確認です。[Microsoft の WGL コンテキスト作成手順](https://learn.microsoft.com/en-us/windows/win32/api/wingdi/nf-wingdi-wglcreatecontext) ／ [Khronos の WGL 拡張仕様](https://registry.khronos.org/OpenGL/extensions/ARB/WGL_ARB_create_context.txt)
- **表示名が `Software CPU | llvmpipe` の場合は CPU 実行です。** 既知のソフトウェア実装を名前で識別します。未知の仮想ドライバーなどは判別できない場合があります。デバイス検出時は実際にコンテキストを作り、同梱の計算シェーダーをコンパイル・リンクします。検出に成功しても、大きなシーンはバッファーや空きメモリーの制約を受けます。[Mesa の LLVMpipe 解説](https://docs.mesa3d.org/drivers/llvmpipe.html)
- シェーダーはアドオンの `astra_ultra/pathtrace.comp` です。GL ローダーは Python の ctypes で OS の API を呼び出します。このアドオンは OpenGL ドライバーや外部の GL ライブラリを同梱しません。
- GL のコンテキストは Blender の描画用コンテキストと分離します。ワーカースレッドは渡された配列だけを読み、Blender API の呼び出しはレンダー元のスレッドに限定します。中断時もワーカーの終了を待ちます。ドライバーのコンパイル、BVH 構築、実行中の GPU 処理が終わるまでは中断が遅れることがあります。[Blender のスレッド利用上の注意](https://docs.blender.org/api/main/info_gotchas_threading.html)

## 速度と画質に関わる設計

1. Rust で CPU 版と共通の SAH ベースの BVH を作り、三角形を葉ごとに並べ替えます。分岐ごとに部分木の次の位置を記録し、光線が境界箱を外れたら部分木全体を読み飛ばします。シェーダーは光線ごとの探索スタックを確保しません。
2. 三角形の辺を転送前に計算し、座標、法線、材質番号を 80 バイトにまとめます。個々のバッファーにはドライバーが報告する `GL_MAX_SHADER_STORAGE_BLOCK_SIZE` の上限があります。今回の 128 MiB 環境では三角形バッファー単体の理論上限は 1,677,721 枚です。メモリー不足などでこれより小さいシーンでも実行できない場合があります。
3. 8×8 のワークグループで 128×128 画素以下のタイルを計算します。1 回のディスパッチで 1〜8 サンプルを積算し、完了したタイルだけを読み戻します。CPU 用のタイル設定とスレッド数設定は GL の実行には適用しません。
4. 乱数は画素番号、サンプル番号、シードから決まります。CPU 版と同じ二次元のスクランブル付き低偏差列、GGX の可視法線分布、Smith の幾何減衰、矩形面光源での多重重点サンプリング、理想屈折を実装しました。太陽と点光源は広がりを無視します。初回はシェーダーのコンパイルに時間がかかる場合があります。

## 単体比較の再現方法

ソースのルートで、対象 OS 用 Rust ライブラリをビルドまたは配置して実行します。

```sh
blender -b --factory-startup -t 4 --python-exit-code 1 -P tests/test_gl.py
```

Linux x86-64、Blender 4.3.2、Mesa llvmpipe（LLVM 19.1.7、OpenGL 4.5、CPU 実行）で実施しました。139×131 画素、513 三角形のシーンで、同条件 3 回の一致、影、上下方向、タイル境界、透過背景、発光、空シーン、開始時の中断を確認しました。さらに矩形面光源・9 サンプル・3 バウンスで Rust CPU と GL の線形 RGBA 出力を直接比較しました。

| 手前の三角形の設定 | 平均絶対誤差 | 最大絶対誤差 |
|---|---:|---:|
| Metallic 0、Transmission 0 | 1.40×10⁻⁸ | 3.10×10⁻⁶ |
| Metallic 1、Transmission 0 | 3.60×10⁻⁸ | 4.05×10⁻⁶ |
| Metallic 0、Transmission 1 | 6.96×10⁻⁹ | 1.24×10⁻⁶ |
| Metallic 0.25、Transmission 0.45 | 1.53×10⁻⁸ | 2.53×10⁻⁶ |

この比較は Astra の 2 つの実装が同じ入力をどう描くかを検査します。Cycles との画質比較や物理 GPU の速度測定は対象外です。実機ではドライバーごとの丸めや交差判定の差が生じます。
