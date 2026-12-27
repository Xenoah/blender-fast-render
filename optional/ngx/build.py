#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compile a private bridge against an existing, licensed local SDK. No SDK downloads."""
from argparse import ArgumentParser
import os
from pathlib import Path
import platform
import subprocess
import sys
import uuid


def existing(path):
    if not path.is_file():
        raise SystemExit(f"Missing build dependency: {path}")
    return str(path)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True, help="Local NVIDIA DLSS SDK root")
    parser.add_argument("--project-id", type=uuid.UUID, required=True, help="Your stable project GUID")
    parser.add_argument("--out", type=Path, required=True, help="Private build directory")
    args = parser.parse_args()
    if platform.machine().lower() not in ("amd64", "x86_64") or not args.project_id.int:
        parser.error("Expected x86-64 and a nonzero project GUID")
    sdk, out = args.sdk.resolve(), args.out.resolve()
    include = sdk / "include"
    for name in ("nvsdk_ngx_vk.h", "nvsdk_ngx_helpers_vk.h", "nvsdk_ngx_helpers.h"):
        existing(include / name)
    src = existing(Path(__file__).resolve().with_name("bridge.cpp"))
    project = f'ASTRA_NGX_PROJECT_ID="{args.project_id}"'
    if sys.platform == "win32":
        vk = os.environ.get("VULKAN_SDK")
        if not vk:
            parser.error("Set VULKAN_SDK in an x64 Visual Studio developer console")
        vk = Path(vk).resolve()
        existing(vk / "Include/vulkan/vulkan.h")
        binary = out / "astra_ngx.dll"
        cmd = ["cl", "/nologo", "/O2", "/MD", "/std:c++17", "/EHsc", "/LD",
               "/I" + str(include), "/I" + str(vk / "Include"), "/D" + project, src,
               "/link", "/OUT:" + str(binary),
               existing(sdk / "lib/Windows_x86_64/x64/nvsdk_ngx_d.lib"),
               existing(vk / "Lib/vulkan-1.lib"), "advapi32.lib", "ole32.lib",
               "shell32.lib", "user32.lib", "version.lib"]
    elif sys.platform == "linux":
        binary = out / "astra_ngx.so"
        cmd = ["c++", "-std=c++17", "-O2", "-fPIC", "-fvisibility=hidden", "-shared",
               "-Wl,--exclude-libs,ALL", "-Wl,-z,defs", "-Wl,-z,now",
               "-I" + str(include), "-D" + project, src,
               existing(sdk / "lib/Linux_x86_64/libnvsdk_ngx.a"),
               "-lvulkan", "-ldl", "-pthread", "-o", str(binary)]
    else:
        parser.error("Only Linux or Windows x86-64 are supported")
    out.mkdir(exist_ok=True, parents=True)
    subprocess.run(cmd, cwd=out, check=True)
    print("Built", existing(binary))


if __name__ == "__main__":
    main()
