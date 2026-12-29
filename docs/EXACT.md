# blender-fast-render 6.3.3　色と差分レンダリング

## どの画素を再計算するか

CPU の Fixed 専用です。毎回 Blender の評価済みシーンを再取得します。Rust 側で、画面サイズ、バウンス、シード、光源の扱い、カメラ、背景、三角形、法線、面のマテリアル番号、光源、UV、テクセルなどの入力をバイト単位で照合します。カメラ、形状、光源、画像などが変わった場合は全画素を再計算します。ワーカー数に依存しない乱数系列を使用します。

各画素の全サンプルについて、光路をたどって出会ったマテリアルを 64 ビットに記録します。番号が 64 ずつ離れた材質は同じビットに入るため、必要な範囲よりも多く計算する場合があります。材質の値だけが変わった場合、以前その材質に当たった可能性のある画素はすべて最初のサンプルから再計算します。旧版と同じく遮蔽は形状だけで判定するため、光路が変化するなら、その最初の原因となる面は必ず以前の光路上にあります。反射や屈折先の変化も含めます。

計算結果は平均化前の RGBA の和を単精度で保持します。試行回数を増やしたときは新規の乱数系列の部分だけを末尾に加えます。回数を減らすと全画素を更新します。乱数系列や演算の順序を変更せず、Fixed では空間フィルターも適応終了も使いません。中断したフレームをキャッシュに登録しません。

保持できるのは同じ Blender プロセスで最後に成功した対象フレーム 1 枚です。入力と画素履歴の見積もりが計 256 MiB を超えると自動で全計算に切り替えます。別途、BVH の保持に最大約 256 MiB を使用します。目安として 1920 × 1080 のピクセル履歴は約 47.5 MiB、三角形 100 万枚分の照合用データは約 91.6 MiB です。メモリーが不足する場合は Incremental CPU と Reuse CPU BVH をオフにして CPU で一度描画するか、アドオンを無効にします。再起動、新規プロセス、変更の多いアニメーションで同じ短縮率は期待できません。

## 変更した点

三角形探索用の境界箱の読み出し、近い子ノードの選択、BVH 構築時のデータ配置を変更しました。面光源について、条件を満たす 4 灯分の GGX と MIS を SSE2 で並列に計算し、光源選択とサンプルの加算順は維持します。CPU は固定設定でも初回に履歴を記録するコストがあります。OpenGL、Vulkan、DLSS には CPU の差分処理を適用しません。

## 測定の再現

Linux のコマンド例です。ソースのルートから実行します。Blender 4.3.2 と、Python 側の NumPy、OpenEXR 3.3 以上が必要です。新旧の各アドオンを別々の Blender プロファイルにインストールしてください。旧版のソースは Git タグ v6.3.2 です。

```bash
export BLENDER_USER_SCRIPTS=/path/to/new/scripts
export BLENDER_USER_CONFIG=/path/to/new/config
mkdir -p "$BLENDER_USER_SCRIPTS/addons" "$BLENDER_USER_CONFIG"
blender -b --factory-startup -t 4 --python-exit-code 1 -P tests/install.py -- dist/blender-fast-render-6.3.3-Blender-x64.zip
blender -b --factory-startup -t 4 --addons blender_fast_render --python-exit-code 1 -P tests/test_incremental.py
bash tests/run_exact.sh /path/to/new-results /path/to/old /path/to/new
```

最後のコマンドは新しい結果ディレクトリに Pelagos.blend を置いてから実行します。試験では 1,093,536 三角形、面光源 5 灯、6 バウンス、シード 42、固定 4 スレッド、16 × 16 タイルを使用。各版の初回は新規プロセスで 1 回ずつ、色変更と無変更は初回後に各 3 回。時間には Blender のシーン変換、入力照合、BVH 処理、光線追跡、結果の受け渡しを含めます。Blender 起動と画像保存は含めません。変更時の時間の基準は、新版の同じプロセスで最後の色を全画素再計算した 1 回です。初回の 6.3.2 比と区別してください。

測定データ ZIP を展開したディレクトリで `python3 speed_files.py --restore` を実行すると重複部分を復元し、全ファイルの SHA-256 を確認できます。ソースのルートから `python3 tests/check_exact.py /path/to/restored-evidence` で再集計します。EXR の RGB はレイヤーの浮動小数点配列を直接比較し、PNG の見た目とは別に判定します。カラーの検証は 16 パッチの中央領域で、線形 RGB の最大許容差は 0.008 です。ユーザー固有の .blend は使っていません。
