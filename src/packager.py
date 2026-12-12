# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from string import Template
from typing import Any

from archivers import BaseArchiver, OptiContainerArchiver, SevenZipArchiver
from config_loader import ForgeContext
from drivers.base_driver import BuildArtifactResult


ARCHIVER_REGISTRY: dict[str, type[BaseArchiver]] = {
    "ofpkg": OptiContainerArchiver,
    "7z": SevenZipArchiver,
}


def get_archiver(fmt: str) -> BaseArchiver:
    cls = ARCHIVER_REGISTRY.get(fmt.lower())
    if not cls:
        raise ValueError(f"Unsupported archive format '{fmt}'. Supported: {sorted(ARCHIVER_REGISTRY)}")
    return cls()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _render_template(tmpl_path: Path, output_path: Path, substitutions: dict[str, str], executable: bool) -> None:
    content = Template(tmpl_path.read_text(encoding="utf-8")).safe_substitute(substitutions)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
    if executable and os.name != "nt":
        output_path.chmod(0o755)


def package_bundle(
    ctx: ForgeContext,
    short_hash: str,
    component_shas: dict[str, str],
    results: list[BuildArtifactResult],
    fmt: str | None = None,
    passphrase: str | None = None,
) -> Path:
    archive_fmt = (fmt or ctx.packager.get("format", "ofpkg")).lower()
    archiver = get_archiver(archive_fmt)
    dict_mb = int(ctx.packager.get("dict_mb", 16))

    build_tag = f"{ctx.build_number:04d}"
    artifact_stem = f"{ctx.series_name}-{ctx.target_os}-{build_tag}-{short_hash}"
    stage_dir = ctx.forge_root / ".cache" / "staging" / artifact_stem
    if stage_dir.exists():
        shutil.rmtree(stage_dir)

    host_dir = stage_dir / "host"
    fw_dir = stage_dir / "firmware"
    scripts_dir = stage_dir / "scripts"
    host_dir.mkdir(parents=True, exist_ok=True)
    fw_dir.mkdir(parents=True, exist_ok=True)
    scripts_dir.mkdir(parents=True, exist_ok=True)

    engine_bin_name = ""
    flasher_bin_name = ""
    app_bin_name = ""
    firmware_bin_name = ""

    for res in results:
        for src_file in res.host_files:
            dst = host_dir / src_file.name
            shutil.copy2(src_file, dst)
            if res.role == "engine" and not src_file.name.endswith(".dll"):
                if "flash" in src_file.name.lower():
                    flasher_bin_name = src_file.name
                else:
                    engine_bin_name = src_file.name
            elif res.role == "app":
                app_bin_name = src_file.name

        if res.firmware_merged_bin and res.firmware_merged_bin.exists():
            dst_fw = fw_dir / res.firmware_merged_bin.name
            shutil.copy2(res.firmware_merged_bin, dst_fw)
            firmware_bin_name = dst_fw.name

        for part in res.firmware_parts:
            if part.exists():
                shutil.copy2(part, fw_dir / part.name)

    ipc_path = (
        ctx.network.get("windows_ipc_path", r"\\.\pipe\OptiFiCommandPipe")
        if ctx.target_os == "windows"
        else ctx.network.get("linux_ipc_path", "/tmp/optifi.sock")
    )
    fw_spec = next((c for c in ctx.components if c.role == "firmware"), None)
    baud_rate = str(fw_spec.firmware.get("baud", 921600) if fw_spec else 921600)

    tmpl_vars = {
        "SERIES_NAME": ctx.series_name,
        "SERIES_DISPLAY": ctx.series_display,
        "FIRMWARE_BIN_NAME": firmware_bin_name,
        "BAUD_RATE": baud_rate,
        "ENGINE_BIN_NAME": engine_bin_name,
        "FLASHER_BIN_NAME": flasher_bin_name,
        "APP_BIN_NAME": app_bin_name,
        "IPC_PATH": ipc_path,
        "LINUX_ADAPTER_NAME": ctx.network.get("linux_adapter", "optifi0"),
    }

    tmpl_dir = ctx.forge_root / "templates"
    if firmware_bin_name:
        _render_template(tmpl_dir / "flash.sh.tmpl", scripts_dir / "flash.sh", tmpl_vars, executable=True)
        _render_template(tmpl_dir / "flash.ps1.tmpl", scripts_dir / "flash.ps1", tmpl_vars, executable=False)
    if engine_bin_name:
        _render_template(tmpl_dir / "launch.sh.tmpl", scripts_dir / "launch.sh", tmpl_vars, executable=True)
        _render_template(tmpl_dir / "launch.ps1.tmpl", scripts_dir / "launch.ps1", tmpl_vars, executable=False)

    checksums: dict[str, str] = {}
    for file_path in sorted(stage_dir.rglob("*")):
        if file_path.is_file():
            rel = file_path.relative_to(stage_dir).as_posix()
            checksums[rel] = sha256_file(file_path)

    manifest: dict[str, Any] = {
        "artifact_id": artifact_stem,
        "series": ctx.series_name,
        "display_name": ctx.series_display,
        "profile": ctx.profile_name,
        "version": ctx.version,
        "build_number": ctx.build_number,
        "short_hash": short_hash,
        "os": ctx.target_os,
        "arch": ctx.arch,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "component_shas": component_shas,
        "usb": ctx.usb,
        "network": ctx.network,
        "entry": {
            "engine": engine_bin_name,
            "flasher": flasher_bin_name,
            "app": app_bin_name,
            "firmware": firmware_bin_name,
            "baud": int(baud_rate),
        },
        "checksums": checksums,
    }

    (stage_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    out_file = ctx.forge_root / "dist" / f"{artifact_stem}{archiver.extension}"
    header_meta = {
        "artifact_id": artifact_stem,
        "series": ctx.series_name,
        "display_name": ctx.series_display,
        "profile": ctx.profile_name,
        "version": ctx.version,
        "build_number": ctx.build_number,
        "short_hash": short_hash,
        "os": ctx.target_os,
        "arch": ctx.arch,
    }

    archiver.pack(stage_dir, out_file, header_meta, passphrase=passphrase, dict_mb=dict_mb)
    (out_file.with_suffix(out_file.suffix + ".sha256")).write_text(
        f"{sha256_file(out_file)}  {out_file.name}\n",
        encoding="utf-8",
    )
    return out_file


def verify_and_extract_bundle(
    archive_file: Path,
    dest_dir: Path,
    current_os: str,
    passphrase: str | None = None,
) -> dict[str, Any]:
    fmt = "7z" if archive_file.suffix == ".7z" else "ofpkg"
    archiver = get_archiver(fmt)
    archiver.unpack(archive_file, dest_dir, passphrase=passphrase)

    manifest_path = dest_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError("Extracted bundle is missing manifest.json")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bundle_os = manifest.get("os")
    if bundle_os and bundle_os != current_os:
        raise RuntimeError(
            f"OS compatibility mismatch: bundle was built for '{bundle_os}', current host is '{current_os}'."
        )

    for rel, expected_sha in manifest.get("checksums", {}).items():
        target = dest_dir / rel
        if not target.exists():
            raise FileNotFoundError(f"Missing bundle file: {rel}")
        actual = sha256_file(target)
        if actual != expected_sha:
            raise ValueError(f"Checksum mismatch for {rel}: expected {expected_sha}, got {actual}")

    return manifest
