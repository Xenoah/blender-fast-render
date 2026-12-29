# Rust コア、ビルドとベンチマーク

## 構成

`native/src` にレンダリング本体があります。CPU 本体は Rust 標準ライブラリと SSE2 を使います。Vulkan 部分は ash、libloading、cfg-if、windows-link を利用し、版は Cargo.lock に固定しています。[Blender の Python API](https://docs.blender.org/api/main/info_overview.html) に従って RenderEngine を登録し、評価済みシーンを連続した NumPy 配列に変換します。F12 の FFI は同期呼び出しです。メモリーの所有権は呼び出し側が保持し、Rust のワーカーは Blender API に触れません。進捗通知とキャンセル照会は呼び出し元のスレッドに戻します。

- `preview.rs` は各ビューポートに専用のスレッドと自前のシーンコピーを保持します。`procedural.rs` は CPU で使用する色の命令列を検査し、レイの交点で評価します。[操作と確認方法](LIVE.md)に詳細があります。
- `bvh.rs` は重心を軸ごとに 12 区間に分け、表面積ヒューリスティックで分割します。CPU は 2 階層を 1 つにまとめ、4 つの境界箱を SSE2 で同時に判定します。交差が近い順に探索し、影は最初の遮蔽で終了します。頂点と辺は葉の順に並べ、法線やマテリアルは最終ヒット後に読みます。
- `integrator.rs` は Lambert 拡散と GGX 反射、可視法線サンプリング、面光源と BSDF の多重重点サンプリング、フレネル近似の理想屈折、ロシアンルーレットを実装します。光源が 3 個以上で CPU の全光源設定がオフの場合、遮蔽前の寄与の輝度に比例して候補を 1 個選び、選択確率で補正してから影を評価します。カメラから最初に当たる面は列挙順の先頭の光源を別に評価します。OpenGL と Vulkan は全光源の影を評価します。
- `sampling.rs` は画素ごとのスクランブル付き 2 次元低偏差列、`textures.rs` は三角形の重心座標から補間した UV とテクセル参照を扱います。
- `tiles.rs` はアトミックな番号で動的にタイルを分けます。同一画素のサンプルは 1 スレッドで順番に加算します。完成タイルだけを容量制限付きチャネルに渡し、出力バッファーへの書き込みを 1 か所に限定します。キャンセル時にもワーカーを結合します。
- `blender_fast_render/engine.py` は Combined パスへ線形 RGBA を一括転送します。`gl.py` は OS の GL 関数とバッファーを管理し、`pathtrace.comp` が光線追跡を行います。コードは [Blender 4.3 の RenderEngine API](https://docs.blender.org/api/4.3/bpy.types.RenderEngine.html) を対象としています。

## ビルド

ソース ZIP のルートで作業します。ZIP には依存ソースと .cargo/config.toml があり、指定のツールチェーンがあればオフラインビルドができます。Git bundle だけから復元した場合は、最初に `cargo fetch --manifest-path native/Cargo.toml --locked` で依存ソースを取得します。検証時の Rust は 1.101.0 stable、Blender は 4.3.2 と 5.1.0 です。Linux の配布バイナリは glibc 2.34 を参照します。対象環境が古い場合はそこでビルドしてください。

```sh
cargo test --manifest-path native/Cargo.toml --locked --offline
cargo build --manifest-path native/Cargo.toml --release --locked --offline
mkdir -p blender_fast_render/bin
cp native/target/release/libastra.so blender_fast_render/bin/
```

Windows の開発端末では Visual Studio の C++ ビルドツールと Rust MSVC ツールチェーンを用いる方法もあります。以下の PowerShell は手順例で、実機未検証です。

```powershell
cargo test --manifest-path native/Cargo.toml --locked --offline
cargo build --manifest-path native/Cargo.toml --release --locked --offline
New-Item -ItemType Directory -Force blender_fast_render/bin
Copy-Item native/target/release/astra.dll blender_fast_render/bin/
```

配布用 Windows DLL の実際のクロスビルドと通知文生成は [WINBUILD.md](WINBUILD.md) を参照してください。両方のバイナリと通知文が揃ったら次を実行します。

```sh
python3 scripts/package.py
```

この操作で `dist/` にアドオン ZIP を作ります。ソース版には現在のコードのほか、作成時点の履歴を復元できる Git bundle があります。

```sh
git clone blender-fast-render-1.0.0.bundle blender-fast-render-history
git -C blender-fast-render-history fsck --full
```

## 実行試験

次は Linux での例です。テスト用の新しいフォルダーから成る Blender プロファイルでインストールを検証します。既存の作業用プロファイルでは実行しないでください。インストール試験は同名のアドオンを上書きします。テストスクリプトは工場出荷時のシーンを使います。

```sh
export BLENDER_USER_SCRIPTS="$PWD/test-profile/scripts"
export BLENDER_USER_CONFIG="$PWD/test-profile/config"
mkdir -p "$BLENDER_USER_SCRIPTS/addons" "$BLENDER_USER_CONFIG"
blender -b --factory-startup -t 4 --python-exit-code 1 -P tests/install.py -- dist/blender-fast-render-1.0.0-Blender-x64.zip
blender -b --factory-startup -t 4 --python-exit-code 1 -P tests/test_gl.py
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/texture.py -- --gl --out results/texture
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/motion.py -- results/motion
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/bench.py -- --mode demo --out results
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/bench.py -- --mode benchmark --quality --repeats 5 --out results
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/bench.py -- --mode gl --out results
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 --python-expr 'import bpy; bpy.context.scene.astra.exact_shadows=True' -P tests/bench.py -- --mode preview --out results --preview-samples 64
```

インストール試験のログには、標準版では使えない DLSS を選んだ際のエラーと、その後の明示的な CPU 切り替えの警告が含まれます。最後に PASS と出ることを確認します。GL の検証には対応ドライバーが必要です。カメラ作例は `-E ASTRA_ULTRA` でも描画できます。

```sh
blender -b results/astra_camera.blend --addons blender_fast_render -E ASTRA_ULTRA -o //frame- -f 1
```

解析は Blender 外の Python で実行します。NumPy、SciPy、Pillow、OpenEXR 3.5.5 を使用します。これらの追加インストールはアドオンの動作には不要です。

```sh
python3 -m pip install numpy scipy pillow OpenEXR==3.5.5
python3 tests/analyze.py results
```

時間は Blender のレンダー演算子の所要時間で、シーンの評価、データ変換、BVH 構築、積算、結果書き込みを含みます。プロセス起動と画像ファイル保存は含みません。初回と交互実行の中央値を別々に記録します。シード固定は速度の反復測定のためです。参照画像は別シードの Cycles CPU 128 spp とし、[シーンリニアの OpenEXR](https://docs.blender.org/manual/en/4.1/render/color_management.html) で誤差を測ります。Cycles 8 spp 以下の RGB RMSE と同等以上の輝度 SSIM を共に満たした Astra の設定から、最短の実測中央値を選びます。これはこのシーンでの指標上の判定で、材質の完全互換や他のシーンでの同等画質を保証しません。

## 1.0.0 の確認

CPU ネイティブ ABI は `0x01000001` です。設定 16 番目のビット 0 が BVH、ビット 1 がサンプルの再利用を表します。旧バージョンと混在させずに更新してください。現在の操作方法とコマンドは [差分描画・色の回帰試験](EXACT.md) にあります。

## 6.3.2 の追加測定

[CPU モード比較と再現手順](SPEED.md) を参照してください。ネイティブ ABI は `0x06030201` です。CPU の設定を 16 個の u32 に拡張し、`astra_render` の末尾に計測結果用の u64 × 3 の書き込み先を追加しました。古いクライアントを混在させず、配布 ZIP 全体を更新してください。

## 6.3.1 の追加測定

[Vulkan のビルドと動作確認](VULKAN.md)、[SPIR-V の再生成](SHADER.md)、[実機測定と回帰検査](VK_BENCH.md)、[別ビルドの DLSS 開発資料](NGX.md)も参照してください。CPU、Cycles CPU、OpenGL をそれぞれ初回 1 回と交互に 5 回測るには次のコマンドを使います。

```sh
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/bench.py -- --mode repeat --repeats 5 --out results/repeat
```

動きとカメラ切り替えを含むガラス・金属シーンを Vulkan と Cycles CPU の 16 spp で描き、別シードの Cycles CPU 128 spp と比較するコマンドです。時間のベンチマークには使用しません。

```sh
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/motion.py -- results/motion --vulkan --reference
```

6.3.1 の測定データ ZIP を results に展開すると、次のコマンドで日本語のレポートを再生成できます。

```sh
python3 tests/vk_release.py results
```
