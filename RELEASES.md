# 配布バージョンと元のタグ

正式版は [v1.0.0](https://github.com/Xenoah/blender-fast-render/releases/tag/v1.0.0) です。[インストール方法](docs/RELEASE-v1.0.0.md)を参照してください。

以前の実装を作成順にプレリリースとして収録しています。各 v0.x.0 タグは元のタグと同一のコミットを指します。旧 ZIP のファイル名、バイナリと Blender に表示される旧バージョンは変更していません。テスト用の中間コミットには独立した配布物がないため、別のリリースを割り当てていません。

| 公開版 | 元のタグ | コミット | 主な変更 |
|---|---|---|---|
| [v0.1.0](https://github.com/Xenoah/blender-fast-render/releases/tag/v0.1.0) | v6.3.0 | `7d83751` | Rust CPU と OpenGL によるパストレーシング、UV 画像、カメラの描画。 |
| [v0.2.0](https://github.com/Xenoah/blender-fast-render/releases/tag/v0.2.0) | v6.3.1 | `db308b5` | Vulkan Ray Query バックエンド、NVIDIA RTX のデバイス判定、任意の NGX アダプターとの接続。 |
| [v0.3.0](https://github.com/Xenoah/blender-fast-render/releases/tag/v0.3.0) | v6.3.2 | `c5cd689` | CPU の三角形探索とシーン変換の高速化、BVH 再利用と適応サンプリング。 |
| [v0.4.0](https://github.com/Xenoah/blender-fast-render/releases/tag/v0.4.0) | v6.3.3 | `67111d1` | 名称を blender-fast-render に変更。ノードの色とカラー属性に対応し、CPU の差分再計算を追加。 |
| [v0.5.0](https://github.com/Xenoah/blender-fast-render/releases/tag/v0.5.0) | v6.3.4 | `406bec1` | オブジェクト色と発光が白くなる問題を修正し、CPU のライブプレビューを追加。 |
| [v1.0.0](https://github.com/Xenoah/blender-fast-render/releases/tag/v1.0.0) | 6.3.4 から移行 | 正式版 | 色修正とプレビューを引き継ぎ、配布版を 1.0.0 に統一。 |

## 再確認した範囲

5 つの旧版は当時の各 ZIP を Linux 版 Blender 4.3.2 の独立した設定環境で導入し直し、対応するコミットの tests/install.py で CPU 描画、透過 EXR、平行投影、非対応デバイスとフォールバックを検査しました。

正式版は Linux 版 Blender 4.3.2 と 5.1.0 で導入と描画を確認しています。5.1.0 では 6.3.4 からの手動更新も検証しました。960 × 720、16 サンプル、3 バウンスで作例の 174 フレームを描いた結果は、6.3.4 のシーンリニア EXR と全画素で RGB が一致しました。すべての版で Windows 実機、物理 GPU、DLSS 推論は未検証です。
