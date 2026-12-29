# NVIDIA RTX と DLSS の対応状況

1.0.0 の **NVIDIA RTX · Vulkan** は KHR Ray Query を使ってフル解像度で描画します。実装は汎用 Vulkan 経路と共通で、RTX 選択時には NVIDIA ベンダー ID、CPU 以外の種別、製品名中の RTX、必要な Vulkan 機能を要求します。対応する製品でも名前が異なる場合は検出しないことがあります。OpenGL は別の実装です。[Vulkan の動作条件と制限](VULKAN.md)を参照してください。

NVIDIA ドライバーが Vulkan の交差判定をどのように実行するかはデバイスに依存します。今回はソフトウェア Vulkan 上の描画と RTX 選択時の拒否まで検証しました。物理 RTX、RT コアの使用、速度、Windows 実行は未検証です。[同じ RTX での Cycles OptiX 比較手順](VK_BENCH.md)をソース版に付属します。GPU の識別子が一致しない場合は比較を中止します。

## NVIDIA SDK の境界

- 標準の Astra で NVIDIA 用の CUDA / OptiX SDK は不要です。比較対象の Cycles は独自に OptiX を利用します。[OptiX の動作要件](https://developer.nvidia.com/designworks/optix/download/) ／ [OptiX SDK 契約](https://github.com/NVIDIA/optix-dev/blob/main/LICENSE.txt) ／ [CUDA EULA](https://docs.nvidia.com/cuda/eula/index.html)
- **RTX + DLSS SR · Optional は標準 ZIP で使用できません。** 開発用の接続コードは別添ソース版の `optional/ngx` です。契約上利用できる公式 SDK、ランタイム、専用アダプターのローカルビルド、対応する実機が必要です。NVIDIA のコード、モデル、ヘッダー、リンク済みアダプターは同梱しません。[利用条件とローカルビルド](NGX.md) ／ [RTX SDKs License](https://github.com/NVIDIA/DLSS/blob/main/LICENSE.txt)
- Windows と Linux ともに NGX Vulkan の直接 API を想定します。Linux で Streamline が使えることは前提にしていません。[NGX Vulkan](https://github.com/NVIDIA/DLSS/blob/main/include/nvsdk_ngx_vk.h) ／ [Linux x86-64 用ライブラリ](https://github.com/NVIDIA/DLSS/tree/main/lib/Linux_x86_64)
- 低解像度の HDR 色、深度、動き、ジッターを入力します。フレーム生成は行いません。SDK によるビルドと推論は未確認です。アダプターがなければ Check device または描画時に診断を行い、CPU 切り替えを許可した場合のみ、通常の CPU フル解像度で再描画します。
