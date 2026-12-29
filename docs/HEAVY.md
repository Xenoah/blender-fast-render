> 旧版の記録です。現行版は [6.3.3 の手順](EXACT.md) を参照してください。

# Astra6.3 Ultra 6.3.1 高負荷試験　Pelagos

## 使い方

Astra6.3 Ultra 6.3.1 を Blender 4.3 にインストールしてください。試験 ZIP の Pelagos.blend を開き、レンダーエンジンで Astra6.3 Ultra を選びます。保存時のエンジンは Cycles です。CPU、フル HD、32 サンプル、6 バウンスで F12 を押すと今回の負荷を再現できます。4K 試験では解像度を 3840 × 2160、サンプル数を 8 に設定します。

4K 8 spp とフル HD 32 spp は、それぞれ 66,355,200 本の一次光線を追跡します。反射、屈折、影の追跡による光線数は含みません。デノイザー、適応サンプリング、CPU 自動切り替えはオフです。Astra CPU のタイルは 16 × 16、光源サンプリングは初期設定を使います。Cycles は CPU で、フィルターは幅 1 の BOX です。

## ファイル

- Pelagos.blend は 738 オブジェクト、732 メッシュオブジェクト、面光源 5 灯、カメラ 1 台を含む独自の作例です。リンクされたメッシュを展開した後の Astra の処理対象は 1,093,536 三角形です。大陸状の配色と惑星の縞は実際の面ごとに設定しています。
- frames/ は 640 × 360 の比較画像と各回の時間です。CPU、Cycles は 16 spp の初回と連続 3 回、ref は Cycles 128 spp、gl と vk はソフトウェアドライバーによる 4 spp の単発検査です。quality.json に線形画像誤差と再現性を収録しています。
- full/ は高解像度試験の記録です。fhd_astra と fhd_cycles の線形 EXR、表示用 PNG、各回の測定値、画質検査結果を含みます。サイズを抑えるため 4K の画像データは ZIP から除外し、表示用 PNG を別途提供しています。4K の検査値と画像ハッシュは記録に残しています。
- regions/ はフル HD 出力の 3 領域に対する独立参照画像です。試し描きで指定した範囲を同じカメラ、同じ出力サイズで Cycles 128 spp によりレンダーしました。Astra と Cycles 32 spp の全画面画像をこの対応範囲だけで比較しました。フル HD の全画面を対象とする誤差指標ではありません。
- logs/ は実行ログ、Linux のプロセス統計、約 0.25 秒ごとのメモリー観測結果です。install.log の DLSS エラーは未導入時の拒否と明示的な CPU 切り替えを試す初期検査です。
- summary.json は各試験の描画時間、プロセス全体の時間、最大 RSS、画質指標と設定をまとめたファイルです。
- tests/ に測定、生成、集計用のスクリプトを収めています。アドオン本体は別配布です。任意のスクリプトを実行する前に内容をご確認ください。

## 計測環境

Linux x86-64、Blender 4.3.2、AMD EPYC 9V74 のクラウド環境で 4 スレッドを指定しました。CPU 割当枠は 4 コア相当、メモリー制限は 16 GiB です。Astra の配布 ZIP の SHA-256 は `7a60d8a9e97d7f4efb8611688ea7274982402a585993689de886b95ecd70300e` です。新規プロファイルに導入後、インストール済みファイル 60 件が ZIP と一致することを確認しました。

時間は bpy.ops.render.render() の呼び出し直前から復帰までを計測しました。Blender 起動、ファイル読み込み、PNG と EXR の保存時間はプロセス全体の所要時間に含めます。高解像度試験は各方式ごとに Blender を起動し、各 1 回計測しました。640 × 360 の反復試験は方式ごとに同一プロセスで行い、初回を除いた 3 回の中央値を記録しました。OS のキャッシュはクリアしていません。実行順序とマシン負荷によって差が出るため、特定の比率が再現される保証はありません。

最大 RSS は Linux の wait4 の ru_maxrss を MiB に換算しました。GPU メモリーの値は含みません。別途 /proc から記録した値には時刻や会計方法の差が生じます。OpenGL 4.5 と Vulkan 1.4.305 は CPU 上の Mesa llvmpipe 環境です。Ubuntu 等で同じ試験を行う場合は各ドライバーを事前に用意します。物理 GPU 上の試験には、実際の機器の記録と検査を行ってください。今回の集計スクリプトは Mesa の結果だけを報告するように作られています。

## 再実行

Linux で Blender に Astra 6.3.1 が導入されている環境を想定しています。新規ディレクトリにコピーして実行します。インストール、計測、解析で使うプロファイルや作業先にご注意ください。作例の再生成スクリプトは工場出荷時のシーンを使います。

```bash
mkdir -p rerun
cp Pelagos.blend rerun/
bash tests/heavy_run.sh "$PWD/rerun" all
```

実行を分ける場合は all を compare、full、mesa、regions、uhd のいずれかに変更します。compare は 640 × 360 の反復試験と参照画像を作成します。full はフル HD の比較、mesa は OpenGL と Vulkan の検査、regions はフル HD の参照領域、uhd は 4K の単発試験です。Linux 以外での時間測定には各 OS に対応したプロセス監視が必要です。Blender 自体を呼び出す例を以下に示します。

```bash
blender -b Pelagos.blend -t 4 --addons astra_ultra --python-exit-code 1 -P tests/heavy_render.py -- rerun/full fhd_astra CPU 1920 32
```

作例をソースから生成する任意のコマンドです。

```bash
blender -b --factory-startup -t 4 --addons astra_ultra --python-exit-code 1 -P tests/heavy_scene.py -- rerun/Pelagos.blend
```

集計には Blender 外の Python、NumPy、SciPy、Pillow、OpenEXR 3.3 以上が必要です。すべての出力ファイルがある再実行ディレクトリを渡します。既存の測定値を保持するため、ZIP を展開した原本ではなくコピー先で実行します。

```bash
python3 tests/heavy_quality.py rerun/frames --strict-repeats
python3 tests/heavy_regions.py rerun
python3 tests/heavy_report.py rerun
```

画質の比較は同一解像度の 32 ビット浮動小数点線形 EXR で行います。参照はシード 1042、試験はシード 42 です。RGB RMSE は小さいほど、輝度 SSIM は大きいほど参照に近い値です。バイアスとノイズを含む差を表します。spikes は周辺 3 × 3 の輝度中央値の 5 倍を超え、輝度が 1 より大きい内部画素の数で、実際の光沢やハイライトも含みます。Astra の理想屈折や影の近似、両方式のサンプリングの違いに注意してください。
