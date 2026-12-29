# Astra Vulkan と Cycles OptiX の測定手順

この手順は Blender から Astra の Vulkan Ray Query と Cycles の OptiX を同じ NVIDIA RTX で実行するためのものです。対象はフル解像度のレンダリングで、DLSS は使用しません。実機がない環境では Mesa による Vulkan 単独の動作検証ができます。

## 準備

Astra の ZIP を Blender にインストールし、ソースのルートを作業ディレクトリにします。コマンド中の `blender` は対象の Blender、`python3` は画像解析用の外部 Python です。Windows では実行ファイルのパスや `py -3` に読み替えてください。解析は NumPy、SciPy、Pillow、OpenEXR 3.3 以降を利用します。これらは Blender の外の仮想環境へインストールします。

```sh
python3 -m pip install numpy scipy Pillow "OpenEXR>=3.3,<4"
```

バックグラウンド測定では `--factory-startup` と `--addons blender_fast_render` を使い、ユーザーの設定を保存しません。ほかのレンダリング処理を止め、測定ごとに別の出力ディレクトリを使ってください。測定記録には GPU UUID、PCI アドレス、機種名、OS、ドライバー版が含まれるため、共有前に確認してください。

## RTX 実機

まずデバイスの照合だけを行います。次のコマンドで本測定を実行し、最後に線形 EXR を読み直して集計します。

```sh
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/vk_bench.py -- --hardware --probe-only
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/vk_bench.py -- --hardware --out vk-rtx --repeats 5
python3 tests/vk_bench.py --report vk-rtx
```

- Astra で `RTX` を選び、CPU フォールバックを無効にします。Vulkan のデバイス UUID を NVIDIA SMI の GPU UUID と突き合わせ、該当 GPU の PCI アドレスを取得します。[Vulkan の識別情報](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceIDProperties.html) ／ [NVIDIA SMI](https://docs.nvidia.com/deploy/nvidia-smi/index.html)
- Cycles が列挙した OptiX ID から PCI ドメイン、バス、デバイスを読み、該当する一台だけを有効にします。CPU 併用、複数 GPU、曖昧な ID、Vulkan 側のソフトウェアデバイス、RTX と確認できない製品、`--cycles-device` による上書きは受け付けません。識別形式が変わった場合も中止します。[Blender 4.3.2 の CUDA デバイス ID](https://github.com/blender/blender/blob/v4.3.2/intern/cycles/device/cuda/device.cpp) ／ [OptiX の列挙処理](https://github.com/blender/blender/blob/v4.3.2/intern/cycles/device/optix/device.cpp)
- NVIDIA SMI は Windows の System32 または NVIDIA Corporation の NVSMI、Linux の `/usr/bin`、`/usr/lib/wsl/lib`、`/usr/local/nvidia/bin` から実行します。仮想化した GPU や識別子が読めない環境では一致を判定できません。設定とデバイス列挙を検査する方式です。ドライバー内部の RT コアの稼働率は測定しません。

## Mesa での単独検証

```sh
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/vk_bench.py -- --software --out vk-mesa
python3 tests/vk_bench.py --report vk-mesa
```

`--software` は Mesa の llvmpipe または lavapipe と判別されたデバイスでのみ進みます。OptiX との比は出力しません。Astra の反復測定に加え、画質評価用に Cycles CPU の参照画像を作ります。既存の `tests/bench.py --mode benchmark` の結果を使う場合は、Blender 側の引数に `--reference-dir 既存の結果フォルダー` を追加してください。デフォルトで参照画像を新規作成します。再利用時は Blender の版、画像サイズ、サンプル数、バウンス数、表示設定とシードなどを検証します。シーン自体を改変した場合は参照画像を作り直してください。

## 指標の読み方

`vk_report.html` は PNG を相対パスで読み込みます。フォルダー全体を一緒に扱ってください。`vk_timings.json` に各回の時間と測定条件、`vk_metrics.json` に各回の画質、時間の中央値、達成条件を記録します。

- 共通のカメラ静物シーン、384×240、8 spp、最大 3 バウンスを使います。デノイズと適応サンプリングは無効です。解像度は `--width` と `--height` で 16 対 10、縦 48 ピクセル以上に設定できます。基準のサンプル数は `--samples`、参照のサンプル数は `--ref-samples` です。
- デバイス確認、シーン構築、設定の切り替え、各エンジンの最初のレンダリングを別々に記録します。同じ Blender プロセス内で各エンジンを一度実行した後、順番を交互に入れ替えて最低 3 回ずつ測定します。初回の前に OS やドライバーのキャッシュは消しません。時間は `bpy.ops.render.render()` の呼び出しから復帰までで、画像保存を含みません。
- シード 1042 の Cycles CPU 128 spp を共通の参照とします。試験画像はシード 42 固定です。線形 RGB の 32 ビット EXR から全成分の RMSE と輝度の SSIM を求めます。SSIM は Rec.709 の係数、基準値 1、11×11 のガウス窓、σ 1.5 で周囲 5 ピクセルを除きます。高輝度値はクリップしません。HDR の外れ値は RMSE に強く影響し、SSIM は露出に依存します。
- 実機では 2、4、8、16 spp の Vulkan を測ります。各設定の平均 RMSE が OptiX 基準以下、平均 SSIM が基準以上になる測定点から最短の反復中央値を選びます。条件を満たさない場合、`quality_match` は `null` です。速度比の分子は OptiX の時間です。補間や未測定値による推定は行いません。ソフトウェア実行では `--quality` で同じサンプル数を追加できます。
- シード固定での繰り返しは時間のばらつきを見る試験です。シーン全般での同等画質やノイズへの頑健さを保証しません。線形 EXR での判定と、表示用の AgX 適用済み PNG は区別して扱います。

## CPU と OpenGL の回帰検査

旧版の `timings.json`、`gl.json`、`astra.exr`、`gl.exr`、`reference.exr` があるディレクトリを `prior` とします。新版は別の `current` に出力します。

```sh
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/bench.py -- --mode astra --out current
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/bench.py -- --mode gl --out current
python3 tests/vk_compare.py --reference prior --current current
```

`current/regression.json` に各経路の最大絶対差、変更チャンネル数、基準画像に対する指標と実測時間を書きます。既定では全画素の完全一致を要求し、不一致なら終了コード 1 です。機器の差などで許容値を設定する場合は `--atol` に線形 RGB の許容絶対差を指定してください。新版の単発時間と旧版の反復中央値は測定条件が異なり、速度比には使えません。

## DLSS 用のフレーム履歴

```sh
python3 tests/test_temporal.py
blender -b --factory-startup -t 1 --python-exit-code 1 -P tests/test_temporal.py
```

このテストは NGX を必要とせず、カメラと前フレーム頂点の配置、ジッター、履歴の破棄を確認します。DLSS の出力品質やハードウェア動作は検証対象外です。

履歴はプロセス内に一組だけ保持し、成功時だけ確定します。入力画素を単位に左上原点の Halton 列を 32 位相で使います。連番の欠落、同一フレームの再実行、シーンやカメラ、投影、レイヤー、解像度、三角形の対応の変更、タイムラインマーカーの通過でリセットします。約 45 度を超える視軸・基底の回転や、正の奥行きの標本中央値の半分を超える移動もカット候補です。急な動作で不要なリセットが起こる場合があります。識別子と頂点番号を維持したまま面の意味を入れ替えるプロシージャル形状や、照明・材質だけの変更は検出できません。複数シーンの交互描画やプロセスをまたぐ分散レンダリングでは履歴が継続しません。
