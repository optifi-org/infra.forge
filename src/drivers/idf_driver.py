# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

from config_loader import ComponentSpec, ForgeContext
from drivers.base_driver import BaseDriver, BuildArtifactResult


def _escape_c_string(value: str) -> str:
    """Escape arbitrary UTF-8 string into a safe C99/C11 string literal body."""
    out: list[str] = []
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 0x20:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(ch)
    return "".join(out)


def write_firmware_override_header(ctx: ForgeContext, override_dir: Path) -> Path:
    """Write compile-time Wi-Fi, USB, and series overrides into an isolated header so secrets never touch CLI/CMake args."""
    override_dir.mkdir(parents=True, exist_ok=True)
    header_path = override_dir / "optifi_build_overrides.h"

    lines = [
        "#pragma once",
        f'#define OPTIFI_BUILD_SERIES "{_escape_c_string(ctx.series_display)}"',
    ]

    wifi = ctx.secrets.get("wifi", {})
    if wifi.get("ssid"):
        lines.append(f'#define OPTIFI_WIFI_SSID "{_escape_c_string(str(wifi["ssid"]))}"')
    if wifi.get("password"):
        lines.append(f'#define OPTIFI_WIFI_PASSWORD "{_escape_c_string(str(wifi["password"]))}"')
    if ctx.usb.get("vid"):
        lines.append(f"#define OPTIFI_USB_VID {ctx.usb['vid']}")
    if ctx.usb.get("pid"):
        lines.append(f"#define OPTIFI_USB_PID {ctx.usb['pid']}")

    content = "\n".join(lines) + "\n"
    if not header_path.exists() or header_path.read_text(encoding="utf-8") != content:
        header_path.write_text(content, encoding="utf-8")
    return header_path


def _should_reset_build_dir(
    build_dir: Path,
    override_dir: Path,
    combined_stamp: Path,
    new_combined_text: str,
) -> bool:
    cache_file = build_dir / "CMakeCache.txt"
    if build_dir.exists() and not cache_file.exists():
        return True
    if cache_file.exists():
        cache_text = cache_file.read_text(encoding="utf-8", errors="ignore")
        if "OPTIFI_WIFI_PASSWORD:" in cache_text or "OPTIFI_WIFI_SSID:" in cache_text:
            return True
        expected_dir = f"OPTIFI_OVERRIDE_DIR:UNINITIALIZED={override_dir}"
        if expected_dir not in cache_text and f"OPTIFI_OVERRIDE_DIR:PATH={override_dir}" not in cache_text:
            return True
    if not combined_stamp.exists() or combined_stamp.read_text(encoding="utf-8") != new_combined_text:
        return True
    return False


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
        comp_cache = cache_dir / comp.component_id
        build_dir = comp_cache / ctx.series_name / ctx.profile_name
        override_dir = comp_cache / f"overrides_{ctx.series_name}_{ctx.profile_name}"
        sdk_override = comp_cache / f"sdkconfig.{ctx.series_name}.{ctx.profile_name}"
        combined_stamp = comp_cache / f"sdkconfig_stamp.{ctx.series_name}.{ctx.profile_name}"

        defaults_base = repo_dir / "sdkconfig.defaults"
        base_text = defaults_base.read_text(encoding="utf-8") if defaults_base.exists() else ""
        overrides = list(ctx.profile.get("sdkconfig_overrides", []))
        new_sdk_text = "\n".join(overrides) + ("\n" if overrides else "")
        new_combined_text = base_text + "\n# --- profile ---\n" + new_sdk_text

        if _should_reset_build_dir(build_dir, override_dir, combined_stamp, new_combined_text):
            shutil.rmtree(build_dir, ignore_errors=True)

        build_dir.mkdir(parents=True, exist_ok=True)
        write_firmware_override_header(ctx, override_dir)

        sdk_override.parent.mkdir(parents=True, exist_ok=True)
        sdk_override.write_text(new_sdk_text, encoding="utf-8")
        combined_stamp.write_text(new_combined_text, encoding="utf-8")

        target = comp.firmware.get("target", "esp32s3")
        flash_size = comp.firmware.get("flash_size", "8MB")
        flash_mode = comp.firmware.get("flash_mode", "dio")

        sdkconfig_path = build_dir / "sdkconfig"
        cmake_defs: list[str] = [
            f"-DOPTIFI_OVERRIDE_DIR={override_dir}",
            f"-DSDKCONFIG={sdkconfig_path}",
        ]

        merged_name = f"optifi-{ctx.series_name}-{ctx.profile_name}-{target}-v{ctx.version}.bin"
        merged_bin = build_dir / merged_name

        sdkconfig_defaults = f"{defaults_base};{sdk_override}"
        needs_set_target = not sdkconfig_path.exists()

        if ctx.target_os == "windows":
            export_ps1 = idf_path / "export.ps1"
            if not export_ps1.exists():
                raise FileNotFoundError(f"ESP-IDF export.ps1 not found at {export_ps1}")
            defs_ps = " ".join(f'"{d}"' for d in cmake_defs)
            set_target_ps = (
                f"idf.py -C '{repo_dir}' -B '{build_dir}' "
                f"-DSDKCONFIG_DEFAULTS='{sdkconfig_defaults}' {defs_ps} set-target {target}; "
                if needs_set_target
                else ""
            )
            ps_cmd = (
                f"& '{export_ps1}'; "
                f"{set_target_ps}"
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
            set_target_sh = (
                f"idf.py -C {shlex.quote(str(repo_dir))} -B {shlex.quote(str(build_dir))} "
                f"-DSDKCONFIG_DEFAULTS={shlex.quote(sdkconfig_defaults)} {defs_sh} set-target {shlex.quote(target)}; "
                if needs_set_target
                else ""
            )
            bash_cmd = (
                f"set -e; "
                f". {shlex.quote(str(export_sh))} >/dev/null 2>&1; "
                f"{set_target_sh}"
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
