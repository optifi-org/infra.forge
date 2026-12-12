# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import glob
import os
import shutil
import subprocess
from pathlib import Path

from config_loader import ComponentSpec, ForgeContext
from drivers.base_driver import BaseDriver, BuildArtifactResult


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

        print(f"[CMAKE] Configuring {comp.component_id} ({build_type})...")
        subprocess.run(cmake_args, check=True)

        jobs = str(os.cpu_count() or 4)
        print(f"[CMAKE] Building {comp.component_id}...")
        subprocess.run(["cmake", "--build", str(build_dir), "--parallel", jobs], check=True)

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

        if ctx.target_os == "windows":
            wintun_candidates = [
                repo_dir / "build" / "wintun.dll",
                repo_dir / "third-party" / "wintun" / "wintun.dll",
                ctx.forge_root / "third-party" / "wintun" / "wintun.dll",
            ]
            seen_names = {p.name.lower() for p in host_files}
            for cand in wintun_candidates:
                if cand.is_file() and "wintun.dll" not in seen_names:
                    host_files.append(cand)
                    seen_names.add("wintun.dll")
                    break

            for dll_name in ("libusb-1.0.dll",):
                if dll_name.lower() in seen_names:
                    continue
                for env_var in ("MINGW_PREFIX",):
                    prefix = os.environ.get(env_var)
                    if prefix:
                        p = Path(prefix) / "bin" / dll_name
                        if p.is_file():
                            host_files.append(p)
                            seen_names.add(dll_name.lower())
                            break

        return BuildArtifactResult(
            component_id=comp.component_id,
            role=comp.role,
            host_files=host_files,
        )
