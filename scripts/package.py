# SPDX-License-Identifier: GPL-3.0-or-later
"""Make the dual-platform legacy add-on ZIP from a complete release build."""
from pathlib import Path
import zipfile

root = Path(__file__).resolve().parent.parent
src = root / "astra_ultra"
dist = root / "dist"
dist.mkdir(exist_ok=True)
out = dist / "Astra6.3-Ultra-Blender-x64.zip"
files = [src / name for name in (
    "__init__.py", "engine.py", "export.py", "cpu.py", "gl.py", "pathtrace.comp",
    "nvidia.py", "bin/libastra.so", "bin/astra.dll",
)]
notices = list((src / "licenses").glob("*"))
if not notices:
    raise SystemExit("Run scripts/wincc --notices astra_ultra/licenses first.")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for path in sorted(files + notices):
        z.write(path, path.relative_to(root))
    for path in [root/"LICENSE", root/"README.md", *sorted((root/"docs").glob("*.md"))]:
        z.write(path, "astra_ultra/" + path.relative_to(root).as_posix())
    # Provide corresponding Rust sources and linker/build tools next to both binaries.
    for path in [root/"native/Cargo.toml", root/"native/Cargo.lock",
                 *sorted((root/"native/src").glob("*.rs")), root/"scripts/wincc", Path(__file__).resolve()]:
        z.write(path, "astra_ultra/sources/" + path.relative_to(root).as_posix())
with zipfile.ZipFile(out) as z:
    assert z.testzip() is None
    assert z.read("astra_ultra/bin/astra.dll")[:2] == b"MZ"
    assert z.read("astra_ultra/bin/libastra.so")[:4] == b"\x7fELF"
    print(out, len(z.namelist()), out.stat().st_size)
