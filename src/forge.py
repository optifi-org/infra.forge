# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import tempfile
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
FORGE_ROOT = SRC_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from config_loader import (  # noqa: E402
    commit_build_number,
    detect_host_os,
    list_components,
    list_profiles,
    list_series,
    load_forge_context,
)
from drivers import get_driver  # noqa: E402
from drivers.base_driver import BuildArtifactResult  # noqa: E402
from flasher import detect_serial_port, flash_merged_firmware, wait_for_native_usb  # noqa: E402
from installer import install_bundle, uninstall_bundle  # noqa: E402
from oflog_reader import find_latest_oflog, follow_oflog, format_summary_text, read_oflog, to_json_payload  # noqa: E402
from packager import get_archiver, package_bundle, verify_and_extract_bundle  # noqa: E402
from repo_fetcher import compute_bundle_short_hash, get_repo_head_sha, resolve_component_dir  # noqa: E402
from runtime_supervisor import run_synchronized_session  # noqa: E402
from standalone_packager import package_standalone_bundle  # noqa: E402
from validator import ValidationError, validate_context  # noqa: E402


def _resolve_passphrase(ctx_secrets: dict, encrypt: bool, cli_key: str | None) -> str | None:
    if not encrypt:
        return None
    if cli_key:
        return cli_key
    env_key = os.environ.get("OPTIFI_ARCHIVE_KEY")
    if env_key:
        return env_key
    cfg_key = ctx_secrets.get("security", {}).get("archive_key")
    if cfg_key:
        return cfg_key
    if sys.stdin.isatty():
        return getpass.getpass("Enter .ofpkg archive passphrase: ")
    raise RuntimeError("Encryption enabled but no passphrase supplied (set OPTIFI_ARCHIVE_KEY or pass --no-encrypt).")


def cmd_list(_args: argparse.Namespace) -> int:
    print("Available Series:    ", ", ".join(list_series(FORGE_ROOT)))
    print("Available Profiles:  ", ", ".join(list_profiles(FORGE_ROOT)))
    print("Registered Components:", ", ".join(list_components(FORGE_ROOT)))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    ctx = load_forge_context(FORGE_ROOT, args.series, args.profile, target_os=args.os)
    try:
        warnings = validate_context(ctx)
    except ValidationError as exc:
        print(f"[VALIDATE] FAILED: {exc}", file=sys.stderr)
        return 1
    for w in warnings:
        print(f"[VALIDATE] WARNING: {w}")
    print(f"[VALIDATE] OK: series={ctx.series_name} os={ctx.target_os} components={[c.component_id for c in ctx.components]}")
    return 0


def _load_prebuilt_firmware(ctx, prebuilt_dir: Path) -> BuildArtifactResult:
    fw_spec = next((c for c in ctx.components if c.role == "firmware"), None)
    target = fw_spec.firmware.get("target", "esp32s3") if fw_spec else "esp32s3"
    expected_name = f"optifi-{ctx.series_name}-{ctx.profile_name}-{target}-v{ctx.version}.bin"
    merged_bin = prebuilt_dir / expected_name
    if not merged_bin.is_file():
        cands = sorted(prebuilt_dir.glob(f"optifi-*{target}*.bin"))
        if not cands:
            raise FileNotFoundError(
                f"Prebuilt merged firmware binary not found in {prebuilt_dir} (expected {expected_name})."
            )
        merged_bin = cands[0]

    part_names = ("bootloader.bin", "partition-table.bin", "optifi_firmware.bin")
    parts = [prebuilt_dir / name for name in part_names if (prebuilt_dir / name).is_file()]
    return BuildArtifactResult(
        component_id="firmware_esp32s3",
        role="firmware",
        firmware_merged_bin=merged_bin,
        firmware_parts=parts,
    )


def cmd_build(args: argparse.Namespace) -> int:
    import shutil

    ctx = load_forge_context(FORGE_ROOT, args.series, args.profile, target_os=args.os)
    need_key = (not args.no_encrypt) and (not args.firmware_only)
    need_wifi_warn = (not args.prebuilt_firmware_dir) and (not os.environ.get("CI"))
    warnings = validate_context(ctx, require_archive_key=need_key, warn_default_wifi=need_wifi_warn)
    for w in warnings:
        print(f"[BUILD] WARNING: {w}")

    component_dirs: dict[str, Path] = {}
    component_shas: dict[str, str] = {}
    for comp in ctx.components:
        repo_dir = resolve_component_dir(ctx, comp, use_fetch=args.fetch)
        component_dirs[comp.component_id] = repo_dir
        component_shas[comp.component_id] = get_repo_head_sha(repo_dir)

    short_hash = compute_bundle_short_hash(component_shas, ctx.profile_name)
    cache_dir = FORGE_ROOT / ".cache" / "builds"
    results = []

    if args.firmware_only:
        fw_out_dir = Path(args.firmware_out_dir).resolve() if args.firmware_out_dir else (FORGE_ROOT / "dist" / "firmware")
        fw_out_dir.mkdir(parents=True, exist_ok=True)
        for comp in ctx.components:
            if comp.role != "firmware":
                continue
            driver = get_driver(comp.driver)
            res = driver.build(ctx, comp, component_dirs[comp.component_id], cache_dir, skip_tests=args.skip_tests)
            if res.firmware_merged_bin and res.firmware_merged_bin.is_file():
                shutil.copy2(res.firmware_merged_bin, fw_out_dir / res.firmware_merged_bin.name)
            for part in res.firmware_parts:
                if part.is_file():
                    shutil.copy2(part, fw_out_dir / part.name)
        print(f"[BUILD] FIRMWARE READY -> {fw_out_dir}")
        return 0

    encrypt = not args.no_encrypt and bool(ctx.packager.get("encrypt", True))
    passphrase = _resolve_passphrase(ctx.secrets, encrypt, args.key)

    for comp in ctx.components:
        if comp.role == "firmware":
            if args.skip_firmware:
                print(f"[BUILD] Skipping firmware component '{comp.component_id}' (--skip-firmware).")
                continue
            if args.prebuilt_firmware_dir:
                prebuilt_dir = Path(args.prebuilt_firmware_dir).resolve()
                print(f"[BUILD] Using prebuilt firmware from {prebuilt_dir}")
                results.append(_load_prebuilt_firmware(ctx, prebuilt_dir))
                continue
        driver = get_driver(comp.driver)
        res = driver.build(ctx, comp, component_dirs[comp.component_id], cache_dir, skip_tests=args.skip_tests)
        results.append(res)

    out_archive = package_bundle(
        ctx=ctx,
        short_hash=short_hash,
        component_shas=component_shas,
        results=results,
        fmt=args.format,
        passphrase=passphrase,
    )
    print(f"[BUILD] SUCCESS -> {out_archive}")

    if args.standalone:
        build_tag = f"{ctx.build_number:04d}"
        artifact_stem = f"{ctx.series_name}-{ctx.target_os}-{build_tag}-{short_hash}"
        stage_dir = FORGE_ROOT / ".cache" / "staging" / artifact_stem
        manifest = json.loads((stage_dir / "manifest.json").read_text(encoding="utf-8"))
        for sa in package_standalone_bundle(stage_dir, manifest, FORGE_ROOT / "dist"):
            print(f"[BUILD] STANDALONE -> {sa}")

    commit_build_number(FORGE_ROOT, ctx.build_number)
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    archive = Path(args.artifact).resolve()
    fmt = "7z" if archive.suffix == ".7z" else "ofpkg"
    meta = get_archiver(fmt).inspect(archive)
    print(json.dumps(meta, indent=2))
    return 0


def _unpack_temp(artifact: Path, passphrase: str | None, tmp_dir: Path) -> dict:
    host_os = detect_host_os()
    if not passphrase and sys.stdin.isatty():
        info = get_archiver("7z" if artifact.suffix == ".7z" else "ofpkg").inspect(artifact)
        if info.get("encrypted"):
            passphrase = getpass.getpass("Enter .ofpkg archive passphrase: ")
    return verify_and_extract_bundle(artifact, tmp_dir, current_os=host_os, passphrase=passphrase)


def _flash_from_manifest(
    tmp_dir: Path,
    manifest: dict,
    host_os: str,
    port_arg: str | None,
    baud_arg: int | None,
    no_reset: bool,
    require_firmware: bool = False,
) -> str | None:
    entry = manifest.get("entry", {})
    fw_name = entry.get("firmware")
    if not fw_name:
        if require_firmware:
            raise RuntimeError("No firmware binary found in bundle manifest.")
        return port_arg

    port = detect_serial_port(host_os, port_arg)
    baud = baud_arg if baud_arg is not None else entry.get("baud", 921600)
    flasher_name = entry.get("flasher", "")
    flasher_bin = (tmp_dir / "host" / flasher_name) if flasher_name else None
    flash_merged_firmware(
        tmp_dir / "firmware" / fw_name,
        port=port,
        baud=baud,
        no_reset=no_reset,
        flasher_bin=flasher_bin,
    )
    usb = manifest.get("usb", {})
    wait_for_native_usb(host_os, vid=usb.get("vid", "303A"), pid=usb.get("pid", "4001"))
    return port


def cmd_flash(args: argparse.Namespace) -> int:
    artifact = Path(args.artifact).resolve()
    passphrase = args.key or os.environ.get("OPTIFI_ARCHIVE_KEY")
    host_os = detect_host_os()

    with tempfile.TemporaryDirectory(prefix="optifi_flash_") as tmp:
        tmp_dir = Path(tmp)
        os.chmod(tmp_dir, 0o700)
        manifest = _unpack_temp(artifact, passphrase, tmp_dir)
        _flash_from_manifest(
            tmp_dir,
            manifest,
            host_os,
            args.port,
            args.baud,
            args.no_reset,
            require_firmware=True,
        )
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    artifact = Path(args.artifact).resolve()
    passphrase = args.key or os.environ.get("OPTIFI_ARCHIVE_KEY")
    host_os = detect_host_os()

    with tempfile.TemporaryDirectory(prefix="optifi_deploy_") as tmp:
        tmp_dir = Path(tmp)
        os.chmod(tmp_dir, 0o700)
        manifest = _unpack_temp(artifact, passphrase, tmp_dir)
        port = args.port
        if not args.no_flash:
            port = _flash_from_manifest(tmp_dir, manifest, host_os, args.port, args.baud, args.no_reset)

        run_synchronized_session(
            bundle_dir=tmp_dir,
            manifest=manifest,
            logs_root=FORGE_ROOT / "logs",
            host_os=host_os,
            uart_port=port,
        )
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    artifact = Path(args.artifact).resolve()
    passphrase = args.key or os.environ.get("OPTIFI_ARCHIVE_KEY")
    host_os = detect_host_os()

    with tempfile.TemporaryDirectory(prefix="optifi_install_") as tmp:
        tmp_dir = Path(tmp)
        os.chmod(tmp_dir, 0o700)
        manifest = _unpack_temp(artifact, passphrase, tmp_dir)
        if args.flash:
            _flash_from_manifest(
                tmp_dir,
                manifest,
                host_os,
                args.port,
                args.baud,
                args.no_reset,
                require_firmware=True,
            )
        install_bundle(bundle_dir=tmp_dir, manifest=manifest, host_os=host_os)
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    uninstall_bundle(host_os=detect_host_os(), purge_logs=args.purge_logs)
    return 0


def cmd_pack_standalone(args: argparse.Namespace) -> int:
    artifact = Path(args.artifact).resolve()
    passphrase = args.key or os.environ.get("OPTIFI_ARCHIVE_KEY")
    with tempfile.TemporaryDirectory(prefix="optifi_pack_sa_") as tmp:
        tmp_dir = Path(tmp)
        os.chmod(tmp_dir, 0o700)
        info = get_archiver("7z" if artifact.suffix == ".7z" else "ofpkg").inspect(artifact)
        if info.get("encrypted") and not passphrase and sys.stdin.isatty():
            passphrase = getpass.getpass("Enter .ofpkg archive passphrase: ")
        target_os = info.get("os") or detect_host_os()
        manifest = verify_and_extract_bundle(artifact, tmp_dir, current_os=target_os, passphrase=passphrase)
        out_dir = Path(args.out_dir).resolve() if args.out_dir else artifact.parent
        for out_file in package_standalone_bundle(tmp_dir, manifest, out_dir):
            print(f"[STANDALONE] SUCCESS -> {out_file}")
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    log_path = Path(args.file).resolve() if args.file else find_latest_oflog(FORGE_ROOT / "logs")
    if not log_path:
        print("[LOGS] No .oflog session file found.", file=sys.stderr)
        return 1
    if not log_path.exists():
        print(f"[LOGS] File not found: {log_path}", file=sys.stderr)
        return 1

    if args.follow:
        try:
            follow_oflog(log_path, include_packets=args.packets)
        except KeyboardInterrupt:
            pass
        return 0

    summary, records = read_oflog(log_path, include_packets=args.packets)
    if args.json:
        print(to_json_payload(summary, records))
        return 0

    print("=== OFLOG SUMMARY ===")
    print(format_summary_text(summary))
    if not args.summary and records:
        print("\n=== DECODED RECORDS ===")
        for rec in records:
            print(rec["text"])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="optifi-forge", description="OptiFi multi-repo build, package, and flash CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List available series, profiles, and components")
    p_list.set_defaults(func=cmd_list)

    p_val = sub.add_parser("validate", help="Validate series and component configuration")
    p_val.add_argument("--series", required=True)
    p_val.add_argument("--profile", default="balanced")
    p_val.add_argument("--os", default=None)
    p_val.set_defaults(func=cmd_validate)

    p_build = sub.add_parser("build", help="Build components and package encrypted .ofpkg artifact")
    p_build.add_argument("--series", required=True)
    p_build.add_argument("--profile", default="balanced")
    p_build.add_argument("--os", default=None)
    p_build.add_argument("--format", default=None, choices=["ofpkg", "7z"])
    p_build.add_argument("--fetch", action="store_true", help="Clone/update component repos from GitHub into .work/")
    p_build.add_argument("--skip-firmware", action="store_true")
    p_build.add_argument("--firmware-only", action="store_true", help="Build only ESP32-S3 firmware binary + parts")
    p_build.add_argument("--firmware-out-dir", default=None, help="Output directory for --firmware-only artifacts")
    p_build.add_argument("--prebuilt-firmware-dir", default=None, help="Reuse prebuilt ESP32-S3 firmware directory instead of invoking ESP-IDF")
    p_build.add_argument("--skip-tests", action="store_true")
    p_build.add_argument("--no-encrypt", action="store_true")
    p_build.add_argument("--key", default=None)
    p_build.add_argument("--standalone", action="store_true", help="Also generate zero-dependency .run (Linux) / -win64.zip (Windows) bundle")
    p_build.set_defaults(func=cmd_build)

    p_ins = sub.add_parser("inspect", help="Inspect unencrypted .ofpkg container metadata")
    p_ins.add_argument("artifact")
    p_ins.set_defaults(func=cmd_inspect)

    p_flash = sub.add_parser("flash", help="Decrypt .ofpkg bundle and flash ESP32-S3 directly")
    p_flash.add_argument("--artifact", required=True)
    p_flash.add_argument("--port", default=None)
    p_flash.add_argument("--key", default=None)
    p_flash.add_argument("--baud", type=int, default=None)
    p_flash.add_argument("--no-reset", action="store_true", help="Pass --before no_reset to esptool after manual BOOT+RST")
    p_flash.set_defaults(func=cmd_flash)

    p_dep = sub.add_parser("deploy", help="Flash ESP32-S3, launch engine + UI, and collect host logs")
    p_dep.add_argument("--artifact", required=True)
    p_dep.add_argument("--port", default=None)
    p_dep.add_argument("--key", default=None)
    p_dep.add_argument("--baud", type=int, default=None)
    p_dep.add_argument("--no-reset", action="store_true", help="Pass --before no_reset to esptool after manual BOOT+RST")
    p_dep.add_argument("--no-flash", action="store_true")
    p_dep.set_defaults(func=cmd_deploy)

    p_inst = sub.add_parser("install", help="Install host engine service, USB udev auto-start, and optifi UI command")
    p_inst.add_argument("--artifact", required=True)
    p_inst.add_argument("--flash", action="store_true", help="Flash ESP32-S3 firmware before installing host services")
    p_inst.add_argument("--port", default=None)
    p_inst.add_argument("--key", default=None)
    p_inst.add_argument("--baud", type=int, default=None)
    p_inst.add_argument("--no-reset", action="store_true", help="Pass --before no_reset to esptool after manual BOOT+RST")
    p_inst.set_defaults(func=cmd_install)

    p_uninst = sub.add_parser("uninstall", help="Remove installed OptiFi systemd service, udev rule, and UI launcher")
    p_uninst.add_argument("--purge-logs", action="store_true", help="Also delete /var/log/optifi session logs")
    p_uninst.set_defaults(func=cmd_uninstall)

    p_logs = sub.add_parser("logs", help="Decode and inspect binary .oflog telemetry logs")
    p_logs.add_argument("--file", default=None, help="Path to session.oflog (defaults to newest session)")
    p_logs.add_argument("--summary", action="store_true", help="Show summary only without listing records")
    p_logs.add_argument("--packets", action="store_true", help="Include per-packet binary latency samples")
    p_logs.add_argument("--follow", "-f", action="store_true", help="Live-tail an active .oflog stream")
    p_logs.add_argument("--json", action="store_true", help="Output decoded summary and records as JSON")
    p_logs.set_defaults(func=cmd_logs)

    p_sa = sub.add_parser("pack-standalone", help="Convert an existing .ofpkg artifact into a zero-dependency Run-and-Play bundle")
    p_sa.add_argument("--artifact", required=True)
    p_sa.add_argument("--key", default=None)
    p_sa.add_argument("--out-dir", default=None)
    p_sa.set_defaults(func=cmd_pack_standalone)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
