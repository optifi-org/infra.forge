# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import glob
import io
import os
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

from config_loader import ComponentSpec, ForgeContext
from drivers.base_driver import BaseDriver, BuildArtifactResult

WINTUN_URL = "https://www.wintun.net/builds/wintun-0.14.1.zip"


def _resolve_wintun_dll(repo_dir: Path, forge_root: Path, cache_dir: Path) -> Path | None:
    candidates = [
        repo_dir / "build" / "wintun.dll",
        repo_dir / "third-party" / "wintun" / "wintun.dll",
        forge_root / "third-party" / "wintun" / "wintun.dll",
        cache_dir / "wintun" / "wintun.dll",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand

    wintun_cache_dir = cache_dir / "wintun"
    wintun_cache_dir.mkdir(parents=True, exist_ok=True)
    cached_dll = wintun_cache_dir / "wintun.dll"
    print(f"[CMAKE] Downloading Wintun runtime from {WINTUN_URL}...")
    with urllib.request.urlopen(WINTUN_URL, timeout=60) as resp:
        data = resp.read()
    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        for member in zf.namelist():
            if member.replace("\\", "/").endswith("bin/amd64/wintun.dll"):
                cached_dll.write_bytes(zf.read(member))
                return cached_dll
    return None


def _resolve_mingw_dll(dll_name: str) -> Path | None:
    search_dirs: list[Path] = []
    mingw_prefix = os.environ.get("MINGW_PREFIX")
    if mingw_prefix:
        search_dirs.append(Path(mingw_prefix) / "bin")
    for compiler in ("g++", "gcc"):
        found = shutil.which(compiler)
        if found:
            search_dirs.append(Path(found).resolve().parent)
    if shutil.which("pkg-config"):
        res = subprocess.run(
            ["pkg-config", "--variable=libdir", "libusb-1.0"],
            capture_output=True,
            text=True,
            check=False,
        )
        libdir = res.stdout.strip()
        if libdir:
            search_dirs.append(Path(libdir).parent / "bin")

    for directory in search_dirs:
        cand = directory / dll_name
        if cand.is_file():
            return cand
    return None


class CmakeDriver(BaseDriver):
    def build(
        self,
        ctx: ForgeContext,
        comp: ComponentSpec,
        repo_dir: Path,
        cache_dir: Path,
        skip_tests: bool = False,
    ) -> BuildArtifactResult:
        build_dir = cache_dir / comp.component_id / ctx.series_name / ctx.target_os
        build_dir.mkdir(parents=True, exist_ok=True)

        build_type = ctx.profile.get("cmake_build_type", "Release")
        cmake_args = [
            "cmake",
            "-S",
            str(repo_dir),
            "-B",
            str(build_dir),
            f"-DCMAKE_BUILD_TYPE={build_type}",
            f"-DOPTIFI_BUILD_SERIES={ctx.series_display}",
        ]

        if ctx.network.get("static_ip"):
            cmake_args.append(f"-DOPTIFI_STATIC_IP_OVERRIDE={ctx.network['static_ip']}")
        if ctx.network.get("gateway_ip"):
            cmake_args.append(f"-DOPTIFI_GATEWAY_IP_OVERRIDE={ctx.network['gateway_ip']}")
        if ctx.usb.get("vid"):
            cmake_args.append(f"-DOPTIFI_USB_VID_OVERRIDE={ctx.usb['vid']}")
        if ctx.usb.get("pid"):
            cmake_args.append(f"-DOPTIFI_USB_PID_OVERRIDE={ctx.usb['pid']}")

        for macro_def in ctx.profile.get("cmake_defs", []):
            cmake_args.append(f"-D{macro_def}")

        if shutil.which("ninja"):
            cmake_args.extend(["-G", "Ninja"])

        if ctx.target_os == "windows":
            mingw_prefix = os.environ.get("MINGW_PREFIX")
            if mingw_prefix:
                gcc_exe = Path(mingw_prefix) / "bin" / "gcc.exe"
                gxx_exe = Path(mingw_prefix) / "bin" / "g++.exe"
                if gcc_exe.is_file() and gxx_exe.is_file():
                    cmake_args.extend([
                        f"-DCMAKE_C_COMPILER={gcc_exe.as_posix()}",
                        f"-DCMAKE_CXX_COMPILER={gxx_exe.as_posix()}",
                    ])

        print(f"[CMAKE] Configuring {comp.component_id} ({build_type})...")
        subprocess.run(cmake_args, check=True)

        jobs = str(os.cpu_count() or 4)
        print(f"[CMAKE] Building {comp.component_id}...")
        subprocess.run(["cmake", "--build", str(build_dir), "--parallel", jobs], check=True)

        staged_win_dlls: list[Path] = []
        if ctx.target_os == "windows":
            wintun_dll = _resolve_wintun_dll(repo_dir, ctx.forge_root, cache_dir)
            if wintun_dll and wintun_dll.is_file():
                dst_wintun = build_dir / "wintun.dll"
                if wintun_dll.resolve() != dst_wintun.resolve():
                    shutil.copy2(wintun_dll, dst_wintun)
                staged_win_dlls.append(dst_wintun)

            for dll_name in ("libusb-1.0.dll",):
                resolved = _resolve_mingw_dll(dll_name)
                if resolved and resolved.is_file():
                    dst_dll = build_dir / dll_name
                    if resolved.resolve() != dst_dll.resolve():
                        shutil.copy2(resolved, dst_dll)
                    staged_win_dlls.append(dst_dll)

        if not skip_tests:
            print(f"[CMAKE] Running CTest for {comp.component_id}...")
            subprocess.run(["ctest", "--test-dir", str(build_dir), "--output-on-failure"], check=True)

        host_files: list[Path] = []
        for pattern in comp.artifacts.get(ctx.target_os, []):
            rel = pattern.replace("build/", "", 1)
            for match in sorted(glob.glob(str(build_dir / rel))):
                p = Path(match)
                if p.is_file():
                    host_files.append(p)

        seen_names = {p.name.lower() for p in host_files}
        for dll in staged_win_dlls:
            if dll.is_file() and dll.name.lower() not in seen_names:
                host_files.append(dll)
                seen_names.add(dll.name.lower())

        return BuildArtifactResult(
            component_id=comp.component_id,
            role=comp.role,
            host_files=host_files,
        )
