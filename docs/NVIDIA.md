# Astra6.3 Ultra の NVIDIA 対応状況

**この版で OptiX による RTX レイトレーシングと DLSS は利用できません。** ドライバーや SDK を別途インストールしても有効になりません。Astra に必要な OptiX のレンダリング処理と DLSS の推論処理が未実装です。OpenGL で NVIDIA GPU を使用できる場合も、OptiX や DLSS の実行を意味しません。

## 検出結果の読み方

- `astra_ultra/nvidia.py` の `probe()` と `dlss_probe()` は、Astra で実行可能かどうかと、その理由を返します。この版ではいずれも `False` です。
- 初回に標準的なインストール先の [nvidia-smi](https://docs.nvidia.com/deploy/nvidia-smi/index.html) を探し、見つかれば GPU 名とドライバーのバージョンを読み取ります。タイムアウトは 2 秒です。複数台のときは先頭の名前と残りの台数を表示します。結果はセッション中キャッシュします。
- `file seen` は、標準的な場所に OptiX のドライバーファイル（`nvoptix.dll`、`libnvoptix.so.1`）または DLSS Super Resolution のランタイム（`nvngx_dlss.dll`、`libnvidia-ngx-dlss.so*`）があるという意味です。SDK のインストール状態、バージョン、初期化の成否は判定しません。ファイルは読み込みません。特殊な設置先、権限制限、仮想環境などでは検出できない場合があります。
- `NVIDIA driver not detected` は標準の場所で管理ツールも CUDA のドライバーファイルも検出できなかった場合です。物理 GPU の有無までは断定できません。

## 実装に必要なもの

**レイトレーシング**　NVIDIA が公表する OptiX SDK 9.1 の対象は Windows と Linux 等の Turing 世代以降の対応 GPU で、R590 以降のドライバーが必要です。開発には C/C++ コンパイラーと CUDA Toolkit を使用します。RT コアの有無は GPU の型番ごとに確認が必要です。Astra から利用するには、対象デバイスの CUDA・OptiX コンテキストを作成し、シーンの加速構造を構築して、レイ生成・交差後の処理・ミス処理を含むパイプラインとシェーダー結合テーブルを用意し、`optixLaunch` の出力を検証する必要があります。[OptiX の動作要件](https://developer.nvidia.com/designworks/optix/download/) ／ [OptiX API](https://raytracing-docs.nvidia.com/optix9/api/group__optix__host__api__launches.html)

**超解像**　NVIDIA の対応表では、GeForce RTX 全世代が DLSS Super Resolution と Ray Reconstruction に対応します。フレーム生成は別機能で、対象世代が異なります。Super Resolution は入力色、出力色、深度、モーションベクトルに加え、ジッターとフレーム履歴を管理します。完成済みの静止画を拡大するだけでは実現できません。[NVIDIA の対応 GPU 表](https://forums.developer.nvidia.com/t/dlss-4-faq/321939) ／ [DLSS の概要](https://developer.nvidia.com/rtx/dlss) ／ [DLSS 実装ガイド](https://github.com/NVIDIA-RTX/Streamline/blob/main/docs/ProgrammingGuideDLSS.md)

Windows なら Streamline の対応グラフィックス API を使い、選択したアダプターで `slGetFeatureRequirements` と `slIsFeatureSupported` を確認します。Linux ネイティブ版では、NVIDIA が配布する DLSS SDK の Linux x86-64 用ライブラリと NGX の Vulkan API が候補です。両 OS とも API に合わせたバッファーの受け渡し、ドライバーとの互換性、実機での初期化と画質検証が必要です。[Streamline 実装ガイド](https://github.com/NVIDIA-RTX/Streamline/blob/main/docs/ProgrammingGuide.md) ／ [Linux 用ライブラリ](https://github.com/NVIDIA/DLSS/tree/main/lib/Linux_x86_64) ／ [NGX Vulkan インターフェース](https://github.com/NVIDIA/DLSS/blob/main/include/nvsdk_ngx_vk.h)

## ライセンスと配布

この ZIP は NVIDIA の SDK、ヘッダー、モデル、ライブラリ、ドライバーを同梱せず、自動取得もしません。将来の実装・配布時には使用版の原文を改めて確認してください。

- OptiX は商用利用も無償ですが、SDK の利用とバイナリの頒布には条件があります。SDK の単体再配布や、SDK 自体にオープンソースライセンスを適用する形態には制限があります。CUDA Toolkit も別契約で再配布可能なファイルを指定しています。[OptiX SDK 契約の第 1・2 節](https://github.com/NVIDIA/optix-dev/blob/main/LICENSE.txt) ／ [CUDA EULA と付録 A](https://docs.nvidia.com/cuda/eula/index.html)
- DLSS・NGX には NVIDIA RTX SDKs License が適用されます。NVIDIA GPU 搭載システム向けの利用、配布物の形式・条件、商用公開前の通知、商標表示、クラウドサービスでの利用制限などを確認してください。SDK にオープンソースライセンスを課す組み込み方も制限されます。Astra の GPL ライセンスをこれらの SDK に適用できるとは扱いません。[RTX SDKs License 本文の第 1・2・4 節および補足条項](https://github.com/NVIDIA/DLSS/blob/main/LICENSE.txt)

## 今回の検証範囲

Linux x86-64 の Blender 4.3.2 バックグラウンド実行で両方の検出関数を呼び出し、NVIDIA ドライバーと該当ファイルが見つからず両機能が無効と表示されることを確認しました。別途 Python で GPU 2 台とライブラリが見つかるケース、GPU が報告されないケース、問い合わせの失敗・タイムアウトを模擬し、いずれでも誤って有効にならないことを確認しました。Windows、NVIDIA GPU 実機、RTX 性能、DLSS 画質は未検証です。
