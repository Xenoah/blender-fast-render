# Astra6.3 Ultra

Blender の F12 レンダリング用に開発した独立型パストレーサーです。アドオンのバージョンは 6.3.2、エンジン ID は `ASTRA_ULTRA` です。CPU は Rust、OpenGL は GLSL、Vulkan は Rust と SPIR-V の計算シェーダーで描画します。Cycles は比較試験にのみ使用します。

## 導入

1. Blender 4.3 の「編集 → プリファレンス → アドオン」を開きます。右上のメニューから「ディスクからインストール」を選び、展開せずに **Astra6.3-Ultra-6.3.2-Blender-x64.zip** を指定します。
2. 「Astra6.3 Ultra」にチェックを入れます。レンダープロパティの「レンダーエンジン」で **Astra6.3 Ultra** を選びます。
3. 最初は **CPU** を選び、カメラとライトを置いたシーンで F12 を押します。付属のカメラ作例は未導入時にも開けるよう、保存時のエンジンを Cycles にしています。ファイルを開いた後で切り替えてください。
4. OpenGL を試す場合は **OpenGL → Check device** で実装名とバージョンを確認します。**Software CPU** と表示された場合はソフトウェア描画です。大きなシーンでメモリー不足になった場合は CPU を選択してください。
5. 対応する NVIDIA GPU では **NVIDIA RTX · Vulkan**、その他の対応機器では **Vulkan · Ray Query** を選び、**Check device** で確認します。**RTX + DLSS SR · Optional** は開発用アダプターを別途用意した場合に限ります。

Blender の[従来型アドオンのインストール手順](https://docs.blender.org/manual/en/4.3/editors/preferences/addons.html)に従う形式です。ネイティブコードを含みます。更新時は、実行中の Blender が古い DLL を保持しないよう、アドオンを無効にして Blender を再起動してから差し替えてください。

| 対象 | 状況 |
|---|---|
| Linux x86-64 | glibc 2.34 以上を想定。Debian 13、Blender 4.3.2 で ZIP インストールと CLI 描画を確認 |
| Windows 10/11 x64 | 64 ビット DLL を同梱。PE 形式、公開関数、依存 DLL を静的検査。Windows での実行は未検証 |
| CPU | Rust、SSE2、追加の Python パッケージ不要。自動並列数または手動指定 |
| OpenGL 4.3 以上 | Linux は EGL、Windows は WGL。Linux の Mesa llvmpipe で検証。物理 GPU は未検証 |
| Vulkan 1.2 と KHR Ray Query | BLAS と TLAS を使った描画。Linux の Mesa ソフトウェア実装で確認 |
| NVIDIA RTX · Vulkan | Vulkan に NVIDIA RTX の機種検査を追加。物理 RTX での描画、速度は未検証 |
| DLSS Super Resolution | 標準配布 ZIP では利用不可。個別ビルド用の NGX 接続コードを別添。公式 SDK ビルドと推論は未検証 |

**Allow CPU fallback** は初期状態でオフです。使えない方式でレンダリングすると理由を表示して停止します。オンにした場合は警告後に CPU で実行します。OpenGL や汎用 Vulkan のドライバーがソフトウェア実装の場合は、実装名を表示してその方式で描画します。[OpenGL の仕様](docs/GL.md) と [NVIDIA の条件](docs/NVIDIA.md) に詳細があります。

## 速度を優先する場合

レンダープロパティで **CPU → CPU Sampling → Adaptive + Filter** を選んでください。まずは Max Samples 32、Minimum Samples 4、Noise Threshold 0.24、Reuse CPU BVH オンで試せます。暗部やガラスの明るさ、細い反射が変わるため、仕上げには Fixed でも確認してください。高速化の実測値と検証方法は [CPU 速度試験](docs/SPEED.md) にあります。

## 設定

| 項目 | 初期値 | 使い方 |
|---|---:|---|
| CPU Sampling | Fixed | 全画素を固定回数計算。Adaptive は画素ごとに早期終了。Adaptive + Filter はさらに輪郭を考慮したノイズ低減を実施 |
| Minimum Samples | 4 | 早期終了までの最小試行数。明るさが不安定なときは増やす |
| Noise Threshold | 0.24 | 小さくすると試行を続ける画素が増える |
| Reuse CPU BVH | オン | 前回と三角形の位置と順序が一致すれば探索構造を再利用 |
| Samples | 16 | 1 画素あたりの試行数。構図確認は 2〜4、静止画の仕上げは 64 以上を目安に調整 |
| Max Bounces | 3 | 0 は最初の面での直接光と発光のみ。ガラスは光が抜けるだけの回数を確保 |
| Seed | 42 | 画素とサンプルごとの疑似乱数を固定 |
| Threads | 0 | CPU ワーカー数。0 で Rust が利用可能な並列数を選択 |
| Tile Size | 16 | CPU のタイルの一辺。複雑なシーンは小さめで負荷を分散 |
| Sample all lights | オフ | CPU の全光源で影を個別に追跡。複数光源によるノイズを減らしたいときに使用 |
| Transparent | シーンに従う | 背景を透過。間接光と反射には背景色を使用 |

## 対応範囲

- 透視・平行投影カメラ、評価済みメッシュ、モディファイア、三角形に変換できるカーブや文字、インスタンス、面ごとのマテリアル、スムーズ法線。各フレームでシーンを再取得します。
- Principled BSDF の基本色、金属度、粗さ、IOR、放射、透過の近似。Diffuse、Glass、Emission の一部に対応します。表面反射は GGX、ガラスは理想屈折で近似します。透明材質も影の判定では光を遮ります。
- Image Texture の Color を Principled の Base Color へ直接接続できます。アクティブなレンダー UV、平面投影、繰り返し、バイリニア補間に限定します。静止画像または生成画像を使用し、合計 16,777,216 テクセルまで。画像アルファ、ミップマップ、UDIM、任意の色空間変換は未対応です。
- 点光源、太陽、矩形・正方形の面光源、一定色のワールド。光源半径と太陽の角度は無視し、スポットは点、円盤は矩形で近似します。発光メッシュは光線が当たったときに寄与します。
- 出力はシーンリニアの Combined RGBA です。Blender のカラー管理と画像保存機能を使用します。CPU の Adaptive + Filter だけが空間フィルターを使用します。低サンプルの光沢面、集光、暗い間接光には明るい点状ノイズが残る場合があります。

**制約**　Cycles の全ノードや物理モデルとの互換性はありません。未対応の入力は定数やビューポート色に置き換える場合があります。HDRI 環境マッピング、SSS、ボリューム、毛髪、モーションブラー、被写界深度、領域レンダー、マルチビュー、複数パス、レンダー表示のライブビューポートは対象外です。通常の単一ビュー・単一ビューレイヤーを推奨します。非常に大きい座標や極小の面では単精度の誤差が生じます。インスタンスの展開、BVH の構築、出力画像のためのメモリーが必要です。

## 実装と試験

- [Rust コアと再現手順](docs/BUILD.md) ／ [Windows 向けビルド](docs/WINBUILD.md)
- [OpenGL の動作条件と回帰テスト](docs/GL.md) ／ [Vulkan の動作条件](docs/VULKAN.md) ／ [RTX と DLSS](docs/NVIDIA.md) ／ [RTX での実測手順](docs/VK_BENCH.md)
- 成果物のソース版にテスト一式、Git 履歴を収めた bundle を付属します。計測版の HTML はローカルで開けます。計測データには PNG、線形 EXR、各回の秒数、測定条件、回帰テストの結果が含まれます。

## ライセンス

ソース版の `optional/ngx` にある独自の接続コードには MIT ライセンスを適用します。その他の Astra のオリジナルコードは **GPL-3.0-or-later** です。本文は [LICENSE](LICENSE) にあります。[Blender の拡張機能ライセンス](https://docs.blender.org/manual/en/4.2/advanced/extensions/licenses.html)を参考にしました。Rust の標準ライブラリなどの告知は配布版の `astra_ultra/licenses/` にあります。[Rust のライセンス方針](https://rust-lang.org/policies/licenses/)も参照してください。Blender 本体、NVIDIA SDK、ドライバーは配布物に含みません。Blender Foundation および NVIDIA とは独立した開発です。
