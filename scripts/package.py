# SPDX-License-Identifier: GPL-3.0-or-later
"""Make the dual-platform legacy add-on ZIP from a complete release build."""
from pathlib import Path
import zipfile
import subprocess
import json

root = Path(__file__).resolve().parent.parent
src = root / "blender_fast_render"
dist = root / "dist"
dist.mkdir(exist_ok=True)
out = dist / "blender-fast-render-1.0.0-Blender-x64.zip"
files = [src / name for name in (
    "__init__.py", "engine.py", "viewport.py", "programs.py", "export.py", "cpu.py", "gl.py", "pathtrace.comp",
    "nvidia.py", "vulkan.py", "temporal.py", "dlss.py", "bin/libastra.so", "bin/astra.dll",
)]
notices = list((src / "licenses").glob("*"))
if not notices:
    raise SystemExit("Run scripts/wincc --notices blender_fast_render/licenses first.")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for path in sorted(files + notices):
        z.write(path, path.relative_to(root))
    for path in [root/"LICENSE", root/"README.md", *sorted((root/"docs").glob("*.md"))]:
        z.write(path, "blender_fast_render/" + path.relative_to(root).as_posix())
    meta = json.loads(subprocess.check_output([
        "cargo", "metadata", "--format-version", "1", "--locked", "--offline",
        "--manifest-path", str(root / "native/Cargo.toml")], cwd=root))
    for crate in meta["packages"]:
        if crate["name"] == "astra":
            continue
        folder = Path(crate["manifest_path"]).parent
        licenses = sorted(f for f in folder.iterdir() if f.name.lower().startswith("license"))
        assert licenses, folder
        for license in licenses:
            z.write(license, f"blender_fast_render/licenses/{crate['name']}-{crate['version']}-{license.name}")
    # Provide corresponding Rust sources and linker/build tools next to both binaries.
    for path in [root/"native/Cargo.toml", root/"native/Cargo.lock",
                 *sorted((root/"native/src").rglob("*.rs")),
                 root/"native/shaders/ray.comp", root/"native/shaders/ray.spv",
                 root/"scripts/compile_shader.py", root/"scripts/x86_64-w64-mingw32-dlltool",
                 root/"scripts/wincc", Path(__file__).resolve()]:
        z.write(path, "blender_fast_render/sources/" + path.relative_to(root).as_posix())
with zipfile.ZipFile(out) as z:
    assert z.testzip() is None
    assert "blender_fast_render/docs/RELEASE-v1.0.0.md" in z.namelist()
    assert b'"version": (1, 0, 0)' in z.read("blender_fast_render/__init__.py")
    assert b'version = "1.0.0"' in z.read("blender_fast_render/sources/native/Cargo.toml")
    assert z.read("blender_fast_render/bin/astra.dll")[:2] == b"MZ"
    assert z.read("blender_fast_render/bin/libastra.so")[:4] == b"\x7fELF"
    print(out, len(z.namelist()), out.stat().st_size)
