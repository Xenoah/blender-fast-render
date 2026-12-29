# DLSS Super Resolution 連携の開発資料

**標準配布の ZIP では DLSS を利用できません。** この資料は別途用意する開発者向けの試験実装を説明します。NVIDIA の SDK、モデル、実行ライブラリ、リンク済みアダプターは配布していません。SDK を使ったコンパイル、Windows、NVIDIA GPU による処理、画質と速度は未検証です。DLSS Ray Reconstruction、フレーム生成、OptiX はこのアダプターの対象外です。

## 条件と権利

- NVIDIA の [DLSS 対応表](https://forums.developer.nvidia.com/t/dlss-4-faq/321939) では GeForce RTX 全世代が Super Resolution に対応します。実際の判定は対象 GPU、OS、ドライバー、ライブラリと出力サイズを使って行います。デバイス名だけで有効にすることはありません。
- [NVIDIA 公式 DLSS SDK](https://github.com/NVIDIA/DLSS) と [RTX SDKs License および補足条項](https://github.com/NVIDIA/DLSS/blob/main/LICENSE.txt) を確認してください。SDK を使う権限と契約への同意は利用者自身の判断が必要です。ここに記したツールは同意処理や SDK 取得を代行しません。NGX 自体には更新・ログ機能があります。
- ここでの作成手順は利用者のローカル環境での検証を想定しています。`optional/ngx/LICENSE` の MIT ライセンスはこのディレクトリの独自コードだけに適用され、NVIDIA の提供物に対する権利は付与しません。Astra 本体は GPL-3.0-or-later です。NVIDIA の契約には、SDK にオープンソースライセンスを課す利用方法の制限があります。ソースの分離や動的リンクだけで再配布が許可されるとは限りません。
- リンク済みの成果物や SDK を含むアドオンの再配布はこの手順に含めません。配布を検討する場合は、SDK の頒布条件、NVIDIA GPU 搭載システムでの利用、クラウド利用制限、商用リリース前の通知、商標・帰属表示、GPL との両立を含めて別途確認してください。

## ローカルビルド

1. x86-64 マシンに C++17 コンパイラー、Vulkan 1.2 以降のヘッダーとローダー用開発ライブラリ、Python 3 を用意します。Windows は x64 の Visual Studio 開発者コンソールを使い、`VULKAN_SDK` を設定します。Linux は `c++` がシステムの Vulkan 開発ファイルを参照できる構成を想定します。
2. 利用権のある公式 SDK を SDK ルートから参照します。想定する構成は `include/nvsdk_ngx_vk.h` などのヘッダーと、Windows の `lib/Windows_x86_64/x64/nvsdk_ngx_d.lib`（/MD）または Linux の `lib/Linux_x86_64/libnvsdk_ngx.a` です。SDK 版によりファイル名や追加リンク依存が変わる場合があります。対応する [公開 Vulkan API](https://github.com/NVIDIA/DLSS/blob/main/include/nvsdk_ngx_vk.h) と [Vulkan 用ヘルパー](https://github.com/NVIDIA/DLSS/blob/main/include/nvsdk_ngx_helpers_vk.h) を確認してください。
3. プロジェクト固有の GUID を設定します。未作成の場合は `python -c "import uuid; print(uuid.uuid4())"` で一度作成し、同じプロジェクトで固定します。認証用の秘密鍵ではありません。
4. 次のコマンドのプレースホルダーを、自分の SDK の場所、プロジェクト GUID、アドオン配布フォルダー外の作業先に置き換えて実行します。スクリプトはコンパイルのみを行います。

```sh
python optional/ngx/build.py --sdk "<SDK_ROOT>" --project-id "<PROJECT_GUID>" --out "<PRIVATE_BUILD_DIR>"
```

5. Blender 終了中に、自分で検証した生成物だけをインストール済み `blender_fast_render/bin/` 内の `astra_ngx.dll` または `astra_ngx.so` として配置します。同じ SDK の正規リリース版 Super Resolution ランタイムを `blender_fast_render/bin/ngx/` に置きます。対象は `nvngx_dlss.dll` または `libnvidia-ngx-dlss.so.<バージョン>` です。アダプター探索は固定パスに限定し、シンボリックリンクを受け付けません。実行ファイルの真正性を検証する機能はないため、自分が信頼できるファイルのみ使用してください。
6. Blender の Python コンソールから `from blender_fast_render import dlss`、続いて `print(dlss.probe())` を実行します。引数なしでは最初の条件適合 NVIDIA Vulkan アダプターで 1920×1080 を試します。レンダーとの一致確認には `dlss.probe(uuid, width, height)` を使います。UUID は Vulkan の `deviceUUID` 16 バイトを順序どおりに並べた 32 桁の十六進文字列です。

## 接続仕様と制限

`dlss.render(rgba, depth, motion, uuid, jitter, width, height, reset=True)` は **Performance モード専用** です。出力は偶数幅・偶数高の不透明なシーンリニア RGBA（float32）です。入力画像は各辺が出力の半分で、すべて左上原点・上から下の行順です。転送時に色と動きを FP16 に変換します。入力の上下反転、投影深度の計算、動きの計算は呼び出し側で行います。

| 引数 | 必要な値 |
|---|---|
| `rgba` | H×W×4、float32、トーンマップ前 HDR、アルファは全画素 1 |
| `depth` | H×W、float32、射影後の通常深度。近平面 0、遠平面 1 |
| `motion` | H×W×2、float32、前フレーム座標 − 現フレーム座標。入力解像度のピクセル数、右向き・下向きが正、ジッターを除外 |
| `jitter` | サンプル位置の画素中心からのオフセット。動きと同じ座標系で各軸 −0.5 ～ 0.5 |
| `reset` | 初回、カメラカット、シーク、履歴が整合しない場合に真。連続フレームだけ偽 |

アダプターは Vulkan インスタンスとデバイスを所有します。NGX が指定する拡張を照合し、デバイスの UUID、サポート判定、ドライバー更新要否、Super Sampling の可否、最適入力サイズを確認します。半解像度が推奨値と一致しなければ停止します。`probe` が成功するのは実際に SR 機能を作成してキューが完了した場合です。推論の成否はフレームごとに別途確認します。

入力は CPU 経由で Vulkan のサンプル画像へ転送し、NGX で評価後に出力を CPU に読み戻します。転送、キュー待機、別デバイス分のメモリーに追加コストがかかります。履歴は 1 プロセスで 1 系列です。デバイスまたはサイズの変更、例外、`dlss.shutdown()` で破棄します。異なる系列を同時利用しないでください。通常の補間に切り替えて DLSS 成功として返す経路はありません。

## 実施した検証

`python tests/test_dlss.py` で入力、未導入、能力不足、評価失敗、再設定の 5 件を検査しました。テストは模擬応答で超解像画像を作りません。Linux では Khronos Vulkan-Headers 1.3.290 と SDK 型のテスト用代替宣言を用い、C++ の構文と C ABI、Mesa ソフトウェアデバイスの拒否を検査しました。別途 Mesa で Vulkan 画像の確保、レイアウト遷移、解放を検証レイヤー付きで確認しました。公式 SDK の型・ライブラリを使った検証は未実施です。

実機検証では Vulkan 検証レイヤーを有効にし、実際の NGX 実行結果とエラー、同一 UUID、入力と出力の各サイズ、ジッターの方向、動体のエッジ、カット直後の履歴、透明フィルムの拒否を確認してください。速度は色・深度・動きの転送と同期を含む総時間で比較します。
