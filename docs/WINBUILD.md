# Windows x86-64 向け DLL の作成

Linux x86-64 から Rust の `x86_64-pc-windows-gnu` ターゲットを使ってクロスコンパイルします。対象は 64 ビット版 Windows 10 / 11 上の x86-64 版 Blender です。Windows 実機での動作は未検証です。生成物は CPython のバージョンに依存しない C ABI の DLL です。[Rust の Windows GNU ターゲット](https://doc.rust-lang.org/rustc/platform-support/windows-gnu.html)

## 手順

検証時は Rust 1.101.0、Zig 0.14.1、GNU binutils の `objdump`、Python 3 を使用しました。以下は Bash でソース ZIP のルートから実行します。Git 版では [依存ソースを事前取得](BUILD.md)してください。Rust は rustup、Zig は単体の公式配布版か PyPI の `ziglang` パッケージを使えます。初回は Zig が MinGW-w64 のライブラリをビルドするため、キャッシュ作成に数分かかることがあります。

```bash
set -eu
export RUSTUP_TOOLCHAIN=1.101.0
rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal
rustup target add x86_64-pc-windows-gnu
python3 -m pip install --target "$PWD/.win-tools" ziglang==0.14.1
export ZIG="$PWD/.win-tools/ziglang/zig"
"$ZIG" version
chmod +x scripts/wincc scripts/x86_64-w64-mingw32-dlltool
export PATH="$PWD/scripts:$PATH"
export CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER="$PWD/scripts/wincc"
cargo build --locked --offline --manifest-path native/Cargo.toml --release --target x86_64-pc-windows-gnu
dll=native/target/x86_64-pc-windows-gnu/release/astra.dll
scripts/wincc --verify "$dll"
mkdir -p blender_fast_render/bin
cp "$dll" blender_fast_render/bin/astra.dll
scripts/wincc --notices blender_fast_render/licenses
```

同じ版の Zig が導入済みなら、pip の行を省き、`ZIG` をその実行ファイルの絶対パスにします。配布時には Astra 本体のライセンス、上で生成した `licenses/` 全体、対応するソースとビルド手順を揃えてください。コンパイラー本体、Windows のシステム DLL、作業ディレクトリは ZIP に入れません。ツールチェーンの版を変更したらライセンス資料とバイナリ検査結果も更新します。

## リンクと検査

`scripts/wincc` はこのプロジェクトの `cdylib` 専用です。Rust の関数公開定義を Zig に渡し、MinGW-w64 の CRT と LLVM libunwind を使います。Rust の要求する `synchronization` は Zig 同梱の `api-ms-win-core-synch-l1-2-0` インポートライブラリに対応付けます。Windows のシステム機能に対する依存です。[Microsoft の同期 API](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitonaddress) ／ [Universal CRT の配布仕様](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment?view=msvc-170)

`--verify` は PE x86-64 DLL の形式と ASLR・NX、`astra_version`・`astra_clear_cache`・`astra_bvh`・`astra_render`・`astra_vk_probe`・`astra_vk_render`・`astra_view_create`・`astra_view_scene`・`astra_view_start`・`astra_view_poll`・`astra_view_free` の公開、直接インポートする DLL 名を検査します。Windows システム DLL と既知の API セット以外が現れたらビルドを再確認してください。これは静的検査です。実際のロード、Blender による描画、ドライバー動作の確認には Windows 環境が必要です。

`--notices` は使用した Rust 標準ライブラリの著作権一覧・ライセンス、Zig、MinGW-w64 のランタイムと個別の例外、musl、LLVM libunwind のライセンス資料を導入済みのツールチェーンから収集します。[MinGW-w64 の配布条件](https://github.com/ziglang/zig/blob/0.14.1/lib/libc/mingw/COPYING) ／ [LLVM libunwind のライセンス](https://github.com/ziglang/zig/blob/0.14.1/lib/libunwind/LICENSE.TXT)
