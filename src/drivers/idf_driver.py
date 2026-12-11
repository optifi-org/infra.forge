# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

from config_loader import ComponentSpec, ForgeContext
from drivers.base_driver import BaseDriver, BuildArtifactResult


class EspIdfDriver(BaseDriver):
    def _resolve_idf_path(self, ctx: ForgeContext) -> Path:
        env_path = os.environ.get("IDF_PATH")
        if env_path:
            return Path(env_path)
        if ctx.target_os == "windows":
            return Path(r"C:\esp\v6.0.1\esp-idf")
        return Path("/home/bread/esp/esp-idf")

    def build(
        self,
        ctx: ForgeContext,
        comp: ComponentSpec,
        repo_dir: Path,
        cache_dir: Path,
        skip_tests: bool = False,
    ) -> BuildArtifactResult:
        _ = skip_tests
        idf_path = self._resolve_idf_path(ctx)
        build_dir = cache_dir / comp.component_id / ctx.series_name / ctx.profile_name
        build_dir.mkdir(parents=True, exist_ok=True)

        defaults_base = repo_dir / "sdkconfig.defaults"
        sdk_override = cache_dir / comp.component_id / f"sdkconfig.{ctx.series_name}.{ctx.profile_name}"
        sdk_override.parent.mkdir(parents=True, exist_ok=True)
        overrides = list(ctx.profile.get("sdkconfig_overrides", []))
        sdk_override.write_text("\n".join(overrides) + ("\n" if overrides else ""), encoding="utf-8")

        target = comp.firmware.get("target", "esp32s3")
        flash_size = comp.firmware.get("flash_size", "8MB")
        flash_mode = comp.firmware.get("flash_mode", "dio")

        cmake_defs: list[str] = [f"-DOPTIFI_BUILD_SERIES={ctx.series_display}"]
        wifi = ctx.secrets.get("wifi", {})
        if wifi.get("ssid"):
            cmake_defs.append(f"-DOPTIFI_WIFI_SSID={wifi['ssid']}")
        if wifi.get("password"):
            cmake_defs.append(f"-DOPTIFI_WIFI_PASSWORD={wifi['password']}")
        if ctx.usb.get("vid"):
            cmake_defs.append(f"-DOPTIFI_USB_VID={ctx.usb['vid']}")
        if ctx.usb.get("pid"):
            cmake_defs.append(f"-DOPTIFI_USB_PID={ctx.usb['pid']}")

        merged_name = f"optifi-{ctx.series_name}-{ctx.profile_name}-{target}-v{ctx.version}.bin"
        merged_bin = build_dir / merged_name

        sdkconfig_defaults = f"{defaults_base};{sdk_override}"

        if ctx.target_os == "windows":
            export_ps1 = idf_path / "export.ps1"
            if not export_ps1.exists():
                raise FileNotFoundError(f"ESP-IDF export.ps1 not found at {export_ps1}")
            defs_ps = " ".join(f'"{d}"' for d in cmake_defs)
            ps_cmd = (
                f"& '{export_ps1}'; "
                f"idf.py -C '{repo_dir}' -B '{build_dir}' "
                f"-DSDKCONFIG_DEFAULTS='{sdkconfig_defaults}' {defs_ps} set-target {target}; "
                f"idf.py -C '{repo_dir}' -B '{build_dir}' "
                f"-DSDKCONFIG_DEFAULTS='{sdkconfig_defaults}' {defs_ps} build; "
                f"Set-Location '{build_dir}'; "
                f"python -m esptool --chip {target} merge_bin -o '{merged_bin}' "
                f"--flash_mode {flash_mode} --flash_size {flash_size} '@flash_args'"
            )
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
                check=True,
            )
        else:
            export_sh = idf_path / "export.sh"
            if not export_sh.exists():
                raise FileNotFoundError(f"ESP-IDF export.sh not found at {export_sh}")
            defs_sh = " ".join(shlex.quote(d) for d in cmake_defs)
            bash_cmd = (
                f"set -e; "
                f". {shlex.quote(str(export_sh))} >/dev/null 2>&1; "
                f"idf.py -C {shlex.quote(str(repo_dir))} -B {shlex.quote(str(build_dir))} "
                f"-DSDKCONFIG_DEFAULTS={shlex.quote(sdkconfig_defaults)} {defs_sh} set-target {shlex.quote(target)}; "
                f"idf.py -C {shlex.quote(str(repo_dir))} -B {shlex.quote(str(build_dir))} "
                f"-DSDKCONFIG_DEFAULTS={shlex.quote(sdkconfig_defaults)} {defs_sh} build; "
                f"cd {shlex.quote(str(build_dir))}; "
                f"python3 -m esptool --chip {shlex.quote(target)} merge_bin -o {shlex.quote(str(merged_bin))} "
                f"--flash_mode {shlex.quote(flash_mode)} --flash_size {shlex.quote(flash_size)} @flash_args"
            )
            subprocess.run(["bash", "-lc", bash_cmd], check=True)

        parts = [
            p
            for p in (
                build_dir / "bootloader" / "bootloader.bin",
                build_dir / "partition_table" / "partition-table.bin",
                build_dir / "optifi_firmware.bin",
            )
            if p.exists()
        ]

        return BuildArtifactResult(
            component_id=comp.component_id,
            role=comp.role,
            firmware_merged_bin=merged_bin,
            firmware_parts=parts,
        )
