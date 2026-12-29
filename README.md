# blender-fast-render

Blender の F12 レンダリングとライブプレビューに対応した独立型パストレーサーです。アドオンのバージョンは 1.0.0、エンジン ID は `ASTRA_ULTRA` です。CPU は Rust、OpenGL は GLSL、Vulkan は Rust と SPIR-V の計算シェーダーで描画します。Cycles は比較試験にのみ使用します。

[v1.0.0 リリースノート](docs/RELEASE-v1.0.0.md)　先行配布版 6.3.4 の機能を維持しています。バージョン番号が小さくなるため、手動で更新してください。

## 導入

旧版 blender-fast-render または Astra6.3 Ultra をお使いの方は、先に旧版を無効にし、Blender を再起動してください。新しいモジュール名は `blender_fast_render` です。既存の .blend のため、内部エンジン ID `ASTRA_ULTRA` と設定の保存先 `Scene.astra` は維持しました。同時に有効化できません。

1. Blender 4.3 以降の「編集 → プリファレンス → アドオン」を開きます。右上のメニューから「ディスクからインストール」を選び、展開せずに **blender-fast-render-1.0.0-Blender-x64.zip** を指定します。
2. 「blender-fast-render」にチェックを入れます。レンダープロパティの「レンダーエンジン」で **blender-fast-render** を選びます。
3. 最初は **CPU** を選び、カメラとライトを置いたシーンで F12 を押します。既存ファイルは開いた後でエンジンを切り替えてください。
4. OpenGL を試す場合は **OpenGL → Check device** で実装名とバージョンを確認します。**Software CPU** と表示された場合はソフトウェア描画です。大きなシーンでメモリー不足になった場合は CPU を選択してください。
5. 対応する NVIDIA GPU では **NVIDIA RTX · Vulkan**、その他の対応機器では **Vulkan · Ray Query** を選び、**Check device** で確認します。**RTX + DLSS SR · Optional** は開発用アダプターを別途用意した場合に限ります。

Blender の[従来型アドオンのインストール手順](https://docs.blender.org/manual/en/4.3/editors/preferences/addons.html)に従う形式です。ネイティブコードを含みます。更新時は、実行中の Blender が古い DLL を保持しないよう、アドオンを無効にして Blender を再起動してから差し替えてください。

| 対象 | 状況 |
|---|---|
| Linux x86-64 | glibc 2.34 以上を想定。Debian 13、Blender 4.3.2 と 5.1.0 で ZIP インストール、F12 相当の描画とビューポート表示を確認 |
| Windows 10/11 x64 | 64 ビット DLL を同梱。PE 形式、公開関数、依存 DLL を静的検査。Windows での実行は未検証 |
| CPU | Rust、SSE2、追加の Python パッケージ不要。自動並列数または手動指定 |
| OpenGL 4.3 以上 | Linux は EGL、Windows は WGL。Linux の Mesa llvmpipe で検証。物理 GPU は未検証 |
| Vulkan 1.2 と KHR Ray Query | BLAS と TLAS を使った描画。Linux の Mesa ソフトウェア実装で確認 |
| NVIDIA RTX · Vulkan | Vulkan に NVIDIA RTX の機種検査を追加。物理 RTX での描画、速度は未検証 |
| DLSS Super Resolution | 標準配布 ZIP では利用不可。個別ビルド用の NGX 接続コードを別添。公式 SDK ビルドと推論は未検証 |

**Allow CPU fallback** は初期状態でオフです。使えない方式でレンダリングすると理由を表示して停止します。オンにした場合は警告後に CPU で実行します。OpenGL や汎用 Vulkan のドライバーがソフトウェア実装の場合は、実装名を表示してその方式で描画します。[OpenGL の仕様](docs/GL.md) と [NVIDIA の条件](docs/NVIDIA.md) に詳細があります。

## レンダープレビュー

3D ビューで **Z → レンダー** を選ぶか、レンダープロパティの **Live Preview · CPU** を押してください。視点移動中は小さな画像で応答し、操作が止まると設定サイズでサンプルを積み重ねます。カメラビューにはテンキーの 0 で切り替えられます。終了するときは **Z → ソリッド** を選びます。

プレビューは CPU を使用し、F12 の解像度やサンプル数を変更しません。重い場合は **Preview Size** を 320、**Preview Samples** を 4 に下げてください。初回とシーン変更時はデータ変換のため操作が一時的に重くなることがあります。[プレビューの仕組みと確認方法](docs/LIVE.md)に制約とテスト手順があります。

## 画質を保って繰り返し描く

**CPU → CPU Sampling → Fixed** で **Incremental CPU** と **Reuse CPU BVH** をオンにします。3 項目とも初期設定です。色を変えると、前回その材質に直接または反射・屈折などで当たった画素を、指定サンプル数で計算し直します。サンプル数を増やす場合は途中の和から再開します。初回と再計算時の違い、メモリー、計測手順は [差分レンダリングの検証](docs/EXACT.md) にまとめました。

## 色が白や灰色になる場合

1.0.0 ではノードグループや Add Shader、Mix Shader の入力をたどります。ひつじのようにオブジェクト色に光沢の発光を足す作例では **CPU** と **Material** を選択してください。CPU では一部の法線・視線・カメラ距離・市松模様・背景色の計算を光線ごとに行います。GPU の最終描画ではこれらの色を近似し、警告します。

1. **Color Source → Material** でシェーダーの色を使います。RGB、Value、Mix、MixRGB、Object Info の Color、カラー属性、定数の Color Ramp と Invert、対応する画像テクスチャの接続を読み取ります。
2. ビューポート表示で色を指定した場合は、マテリアルの色なら **Viewport**、オブジェクトの色なら **Object** を選びます。どちらも表示色を使う簡易マテリアルです。Solid 表示のランダム色には対応しません。
3. 書き出した画像だけが白黒なら、出力プロパティのカラーを **RGB** または **RGBA** にします。B&W のときはレンダーパネルに警告を出します。完全に白く飛ぶときはライト強度と露出も確認してください。

## 設定

| 項目 | 初期値 | 使い方 |
|---|---:|---|
| Preview Size | 512 | プレビューの長辺の上限（ピクセル） |
| Preview Samples | 8 | 操作停止後の最大サンプル数 |
| Preview Bounces | 2 | プレビューの最大反射・屈折回数 |
| Color Source | Material | シェーダー、マテリアル表示色、オブジェクト表示色を選択 |
| Incremental CPU | オン | Fixed で同じ入力のサンプルを再利用。保持できるのは概算 256 MiB までの 1 枚 |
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
- 画像は平面投影、繰り返し、バイリニア補間、UV と定数の Point マッピングに対応。基本色の計算で使える空間入力は画像かカラー属性 1 つです。属性は頂点または面コーナーの色で、三角形あたり 4 テクセル相当を使います。静止画像または生成画像を使用し、合計 16,777,216 テクセルまで。画像アルファ、ミップマップ、UDIM、任意の色空間変換は未対応です。
- 点光源、太陽、矩形・正方形の面光源、一定色のワールドと CPU での一部のグラデーション背景。光源半径と太陽の角度は無視し、スポットは点、円盤は矩形で近似します。発光メッシュは光線が当たったときに寄与します。
- 出力はシーンリニアの Combined RGBA です。Blender のカラー管理と画像保存機能を使用します。CPU の Adaptive + Filter だけが空間フィルターを使用します。低サンプルの光沢面、集光、暗い間接光には明るい点状ノイズが残る場合があります。

**制約**　Cycles の全ノードや物理モデルとの互換性はありません。未対応の入力は定数やビューポート色に置き換える場合があります。HDRI 環境マッピング、SSS、ボリューム、毛髪、モーションブラー、被写界深度、領域レンダー、マルチビュー、複数パスは対象外です。通常の単一ビュー・単一ビューレイヤーを推奨します。非常に大きい座標や極小の面では単精度の誤差が生じます。インスタンスの展開、BVH の構築、出力画像のためのメモリーが必要です。

## 実装と試験

- [Rust コアと再現手順](docs/BUILD.md) ／ [Windows 向けビルド](docs/WINBUILD.md)
- [OpenGL の動作条件と回帰テスト](docs/GL.md) ／ [Vulkan の動作条件](docs/VULKAN.md) ／ [RTX と DLSS](docs/NVIDIA.md) ／ [RTX での実測手順](docs/VK_BENCH.md)
- 成果物のソース版にテスト一式、Git 履歴を収めた bundle を付属します。計測版の HTML はローカルで開けます。計測データには PNG、線形 EXR、各回の秒数、測定条件、回帰テストの結果が含まれます。

## ライセンス

ソース版の `optional/ngx` にある独自の接続コードには MIT ライセンスを適用します。その他の blender-fast-render のオリジナルコードは **GPL-3.0-or-later** です。本文は [LICENSE](LICENSE) にあります。[Blender の拡張機能ライセンス](https://docs.blender.org/manual/en/4.2/advanced/extensions/licenses.html)を参考にしました。Rust の標準ライブラリなどの告知は配布版の `blender_fast_render/licenses/` にあります。[Rust のライセンス方針](https://rust-lang.org/policies/licenses/)も参照してください。Blender 本体、NVIDIA SDK、ドライバーは配布物に含みません。Blender Foundation および NVIDIA とは独立した開発です。
