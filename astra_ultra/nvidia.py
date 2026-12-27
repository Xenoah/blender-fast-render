# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only NVIDIA diagnostics. This build has no OptiX or NGX renderer.

Keep native driver calls out of Blender. Even an RTX device and a library
file do not prove that this application can create the required pipelines.
"""

from functools import lru_cache
import os
from pathlib import Path
import subprocess
import sys


def _locations():
    if sys.platform == "win32":
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        nv = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation"
        smi = (system / "nvidia-smi.exe", nv / "NVSMI" / "nvidia-smi.exe")
        libs = (system, system / "DriverStore" / "FileRepository")
        return smi, libs, ("nvcuda.dll", "nvoptix.dll", "nvngx_dlss.dll")
    smi = (Path("/usr/bin/nvidia-smi"), Path("/usr/lib/wsl/lib/nvidia-smi"),
           Path("/usr/local/nvidia/bin/nvidia-smi"))
    libs = tuple(map(Path, ("/usr/lib/x86_64-linux-gnu", "/usr/lib64", "/usr/lib",
                            "/usr/lib/wsl/lib", "/usr/local/nvidia/lib64")))
    return smi, libs, ("libcuda.so.1", "libnvoptix.so.1", "libnvidia-ngx-dlss.so*")


def _has_file(dirs, name):
    for folder in dirs:
        try:
            if not folder.is_absolute():
                continue
            # Windows DCH drivers can keep nvoptix.dll in the driver store.
            pattern = ("nv*.inf_*/" if folder.name == "FileRepository" else "") + name
            if any(path.is_file() for path in folder.glob(pattern)):
                return True
        except OSError:
            continue
    return False


def _gpu(smi, cuda_seen):
    # Do not execute a same-named tool from a project folder or the PATH.
    for tool in smi:
        try:
            if not tool.is_absolute() or not tool.is_file():
                continue
            reply = subprocess.run(
                [str(tool), "--query-gpu=name,driver_version", "--format=csv,noheader"],
                check=True, timeout=2, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            rows = [line.rsplit(",", 1) for line in reply.stdout.splitlines() if "," in line]
            if rows:
                name, driver = rows[0]
                extra = f" +{len(rows) - 1}" if len(rows) > 1 else ""
                return f"{name.strip()}{extra} ({driver.strip()})"
            return "No GPU reported"
        except (OSError, subprocess.SubprocessError):
            return "NVIDIA query failed"
    return "CUDA file found, GPU unconfirmed" if cuda_seen else "NVIDIA driver not detected"


@lru_cache(maxsize=1)
def diagnostics():
    """One best-effort snapshot per session. Runtime files are never loaded."""
    if sys.platform not in ("win32", "linux"):
        return "Unsupported OS", False, False
    smi, libs, (cuda, optix, dlss) = _locations()
    gpu = _gpu(smi, _has_file(libs, cuda))
    local = (Path(__file__).parent, Path(sys.executable).parent)
    return gpu, _has_file(libs, optix), _has_file(local + libs, dlss)


def probe():
    gpu, optix, _ = diagnostics()
    status = "file seen" if optix else "file not seen"
    return False, f"OptiX not integrated ({status}) | {gpu}"


def dlss_probe():
    gpu, _, dlss = diagnostics()
    status = "file seen" if dlss else "file not seen"
    return False, f"DLSS not integrated ({status}) | {gpu}"
