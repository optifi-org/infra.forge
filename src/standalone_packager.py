# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import hashlib
import lzma
import os
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from installer import (
    DEFAULT_BIN_LINK,
    DEFAULT_INSTALL_ROOT,
    DEFAULT_LOG_DIR,
    DESKTOP_ENTRY_PATH,
    SERVICE_NAME,
    SYSTEMD_UNIT_PATH,
    UDEV_RULE_PATH,
    render_desktop_entry,
    render_systemd_cleanup_script,
    render_systemd_service,
    render_udev_rule,
    render_ui_launcher,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _render_linux_self_extractor_stub(
    manifest: dict[str, Any],
    payload_sha256: str,
) -> bytes:
    entry = manifest.get("entry", {})
    network = manifest.get("network", {})
    usb = manifest.get("usb", {})

    engine_name = shlex.quote(entry.get("engine", "optifi-core-engine"))
    app_name = shlex.quote(entry.get("app", "optifi-app-rust"))
    flasher_name = shlex.quote(entry.get("flasher", "optifi-flash"))
    fw_name = shlex.quote(entry.get("firmware", ""))
    baud = shlex.quote(str(entry.get("baud", 460800)))
    series_name = shlex.quote(manifest.get("series", "velocity"))
    series_display = shlex.quote(manifest.get("display_name", "OptiFi Bridge"))
    artifact_id = shlex.quote(manifest.get("artifact_id", "optifi"))
    adapter_name = shlex.quote(network.get("linux_adapter", "optifi0"))
    ipc_sock = shlex.quote(network.get("linux_ipc_path", "/tmp/optifi.sock"))
    vid_hex = shlex.quote(usb.get("vid", "303A").lower().removeprefix("0x").zfill(4))
    pid_hex = shlex.quote(usb.get("pid", "4001").lower().removeprefix("0x").zfill(4))

    header = f"""#!/bin/sh
# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
set -eu

ARTIFACT_ID={artifact_id}
SERIES_NAME={series_name}
SERIES_DISPLAY={series_display}
ENGINE_BIN={engine_name}
APP_BIN={app_name}
FLASHER_BIN={flasher_name}
FIRMWARE_BIN={fw_name}
DEFAULT_BAUD={baud}
ADAPTER_NAME={adapter_name}
IPC_SOCK={ipc_sock}
USB_VID={vid_hex}
USB_PID={pid_hex}
PAYLOAD_SHA256={shlex.quote(payload_sha256)}
SERVICE_NAME={shlex.quote(SERVICE_NAME)}
INSTALL_ROOT={shlex.quote(str(DEFAULT_INSTALL_ROOT))}
LOG_DIR={shlex.quote(str(DEFAULT_LOG_DIR))}
BIN_LINK={shlex.quote(str(DEFAULT_BIN_LINK))}
SYSTEMD_UNIT={shlex.quote(str(SYSTEMD_UNIT_PATH))}
UDEV_RULE={shlex.quote(str(UDEV_RULE_PATH))}
DESKTOP_FILE={shlex.quote(str(DESKTOP_ENTRY_PATH))}

usage() {{
  cat <<EOF
OptiFi Standalone Zero-Dependency Bundle ($ARTIFACT_ID)
Usage:
  $0                          Run and Play (elevate bridge engine + launch native UI)
  $0 run                      Same as default Run and Play
  $0 --flash [--port DEV] [--baud N] [--no-reset]
                              Flash bundled ESP32-S3 firmware without Python or ESP-IDF
  $0 --install                Install plug-and-play systemd service, udev rule & 'optifi' launcher
  $0 --uninstall              Clean network, stop/delete service & remove installed files
  $0 --inspect                Print embedded manifest.json and verify integrity
  $0 --extract-dir <DIR>      Extract standalone payload into <DIR> without executing
  $0 --help                   Show this help
EOF
}}

MODE="run"
EXTRACT_DIR=""
FLASH_ARGS=""

if [ "$#" -gt 0 ]; then
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    run)
      MODE="run"
      shift
      ;;
    --flash)
      MODE="flash"
      shift
      ;;
    --install)
      MODE="install"
      shift
      ;;
    --uninstall)
      MODE="uninstall"
      shift
      ;;
    --inspect)
      MODE="inspect"
      shift
      ;;
    --extract-dir)
      if [ "$#" -lt 2 ]; then
        echo "[OPTIFI] Missing directory for --extract-dir" >&2
        exit 2
      fi
      MODE="extract"
      EXTRACT_DIR="$2"
      shift 2
      ;;
  esac
fi

ARCHIVE_LINE=$(awk '/^__OPTIFI_ARCHIVE_BELOW__$/{{print NR + 1; exit 0}}' "$0")
if [ -z "$ARCHIVE_LINE" ]; then
  echo "[OPTIFI] Corrupted standalone archive header." >&2
  exit 1
fi

verify_payload() {{
  if command -v sha256sum >/dev/null 2>&1; then
    ACTUAL=$(tail -n +"$ARCHIVE_LINE" "$0" | sha256sum | awk '{{print $1}}')
    if [ "$ACTUAL" != "$PAYLOAD_SHA256" ]; then
      echo "[OPTIFI] Integrity check FAILED: expected $PAYLOAD_SHA256, got $ACTUAL" >&2
      exit 1
    fi
  fi
}}

extract_to() {{
  DEST="$1"
  mkdir -p "$DEST"
  if ! command -v xz >/dev/null 2>&1; then
    echo "[OPTIFI] Missing 'xz' decompressor utility." >&2
    exit 1
  fi
  tail -n +"$ARCHIVE_LINE" "$0" | xz -dc | tar -xf - -C "$DEST"
}}

run_priv() {{
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif [ -t 0 ] && command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  elif command -v pkexec >/dev/null 2>&1; then
    pkexec "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    echo "[OPTIFI] Root privileges required (neither sudo nor pkexec available)." >&2
    exit 1
  fi
}}

if [ "$MODE" = "extract" ]; then
  verify_payload
  extract_to "$EXTRACT_DIR"
  echo "[OPTIFI] Extracted standalone bundle to: $EXTRACT_DIR"
  exit 0
fi

WORK_DIR=$(mktemp -d /tmp/optifi_standalone_XXXXXX)
ENGINE_PID=""

cleanup_tmp() {{
  rm -rf "$WORK_DIR"
}}

verify_payload
extract_to "$WORK_DIR"

if [ "$MODE" = "inspect" ]; then
  cat "$WORK_DIR/manifest.json"
  echo ""
  cleanup_tmp
  exit 0
fi

if [ "$MODE" = "uninstall" ]; then
  run_priv sh -c '
    systemctl stop "$1" 2>/dev/null || true
    systemctl disable "$1" 2>/dev/null || true
    sh "$2" || true
    rm -f "$3" "$4" "$5" "$6"
    rm -rf "$7"
    systemctl daemon-reload 2>/dev/null || true
    udevadm control --reload-rules 2>/dev/null || true
  ' _ "$SERVICE_NAME" "$WORK_DIR/install/optifi-cleanup.sh" "$SYSTEMD_UNIT" "$UDEV_RULE" "$BIN_LINK" "$DESKTOP_FILE" "$INSTALL_ROOT"
  echo "[OPTIFI] Service deleted and host network restored."
  cleanup_tmp
  exit 0
fi

if [ "$MODE" = "install" ]; then
  if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "$SERVICE_NAME"; then
    run_priv systemctl stop "$SERVICE_NAME" || true
  fi
  run_priv sh -c '
    install -d -m 0755 "$1/bin" "$2"
    install -D -m 0755 "$3/host/$4" "$1/bin/$4"
    install -D -m 0755 "$3/host/$5" "$1/bin/$5"
    if [ -n "$6" ] && [ -f "$3/host/$6" ]; then
      install -D -m 0755 "$3/host/$6" "$1/bin/$6"
    fi
    install -D -m 0755 "$3/install/optifi-cleanup.sh" "$1/bin/optifi-cleanup.sh"
    install -D -m 0644 "$3/manifest.json" "$1/manifest.json"
    install -D -m 0755 "$3/install/optifi" "$7"
    install -D -m 0644 "$3/install/optifi.desktop" "$8"
    install -D -m 0644 "$3/install/optifi-engine.service" "$9"
    install -D -m 0644 "$3/install/99-optifi-usb.rules" "${{10}}"
    systemctl daemon-reload
    udevadm control --reload-rules 2>/dev/null || true
  ' _ "$INSTALL_ROOT" "$LOG_DIR" "$WORK_DIR" "$ENGINE_BIN" "$APP_BIN" "$FLASHER_BIN" "$BIN_LINK" "$DESKTOP_FILE" "$SYSTEMD_UNIT" "$UDEV_RULE"
  echo "[OPTIFI] Installed plug-and-play system service ($INSTALL_ROOT) & '$BIN_LINK'."
  cleanup_tmp
  exit 0
fi

if [ "$MODE" = "flash" ]; then
  if [ -z "$FIRMWARE_BIN" ] || [ ! -f "$WORK_DIR/firmware/$FIRMWARE_BIN" ]; then
    echo "[OPTIFI] Firmware binary missing from standalone bundle." >&2
    cleanup_tmp
    exit 1
  fi
  if [ ! -x "$WORK_DIR/host/$FLASHER_BIN" ]; then
    echo "[OPTIFI] Native flasher binary missing ($FLASHER_BIN)." >&2
    cleanup_tmp
    exit 1
  fi
  BAUD_ARG="$DEFAULT_BAUD"
  if [ "$BAUD_ARG" = "921600" ]; then
    BAUD_ARG="460800"
  fi
  EXTRA_PORT_FLAG=""
  if [ "$#" -gt 0 ]; then
    case "$1" in
      -*) ;;
      *) EXTRA_PORT_FLAG="$1"; shift ;;
    esac
  fi
  if [ -n "$EXTRA_PORT_FLAG" ]; then
    "$WORK_DIR/host/$FLASHER_BIN" --bin "$WORK_DIR/firmware/$FIRMWARE_BIN" --baud "$BAUD_ARG" --port "$EXTRA_PORT_FLAG" "$@"
  else
    "$WORK_DIR/host/$FLASHER_BIN" --bin "$WORK_DIR/firmware/$FIRMWARE_BIN" --baud "$BAUD_ARG" "$@"
  fi
  RC=$?
  cleanup_tmp
  exit $RC
fi

# Default: Run and Play
USER_LOG_DIR="${{XDG_DATA_HOME:-$HOME/.local/share}}/optifi/logs/$SERIES_NAME-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$USER_LOG_DIR"
ENGINE_PID_FILE="$WORK_DIR/engine.pid"

cleanup_session() {{
  if [ -f "$ENGINE_PID_FILE" ]; then
    EPID=$(cat "$ENGINE_PID_FILE" 2>/dev/null || true)
    if [ -n "$EPID" ]; then
      run_priv kill -TERM "$EPID" 2>/dev/null || true
    fi
  fi
  run_priv sh "$WORK_DIR/install/optifi-cleanup.sh" >/dev/null 2>&1 || true
  cleanup_tmp
}}

trap cleanup_session EXIT INT TERM

if [ ! -S "$IPC_SOCK" ]; then
  echo "[OPTIFI] Starting bridge engine ($SERIES_DISPLAY) -> $USER_LOG_DIR/engine.log"
  run_priv sh -c '
    "$1" --oflog "$2" >"$3" 2>&1 &
    echo $! > "$4"
  ' _ "$WORK_DIR/host/$ENGINE_BIN" "$USER_LOG_DIR/session.oflog" "$USER_LOG_DIR/engine.log" "$ENGINE_PID_FILE"
  TRY=0
  while [ "$TRY" -lt 40 ] && [ ! -S "$IPC_SOCK" ]; do
    sleep 0.1
    TRY=$((TRY + 1))
  done
else
  echo "[OPTIFI] Reusing active bridge socket $IPC_SOCK"
fi

echo "[OPTIFI] Launching $SERIES_DISPLAY UI..."
"$WORK_DIR/host/$APP_BIN" >"$USER_LOG_DIR/app.log" 2>&1 || true
exit 0
__OPTIFI_ARCHIVE_BELOW__
"""
    return header.encode("utf-8")


def _render_iexpress_sed(
    source_dir: Path,
    target_exe: Path,
    file_names: list[str],
    display_name: str,
) -> bytes:
    file_entries = "\r\n".join(f'FILE{idx}="{name}"' for idx, name in enumerate(file_names))
    file_refs = "\r\n".join(f"%FILE{idx}%=" for idx in range(len(file_names)))
    sed_text = (
        "[Version]\r\n"
        "Class=IEXPRESS\r\n"
        "SEDVersion=3\r\n"
        "[Options]\r\n"
        "PackagePurpose=InstallApp\r\n"
        "ShowInstallProgramWindow=0\r\n"
        "HideExtractAnimation=0\r\n"
        "UseLongFileName=1\r\n"
        "InsideCompressed=1\r\n"
        "CAB_FixedSize=0\r\n"
        "CAB_ResvCodeSigning=0\r\n"
        "RebootMode=N\r\n"
        "InstallPrompt=%InstallPrompt%\r\n"
        "DisplayLicense=%DisplayLicense%\r\n"
        "FinishMessage=%FinishMessage%\r\n"
        f"TargetName={target_exe}\r\n"
        f"FriendlyName={display_name}\r\n"
        "AppLaunched=cmd.exe /c OptiFi-RunAndPlay.bat\r\n"
        "PostInstallCmd=<None>\r\n"
        "AdminQuietInstCmd=\r\n"
        "UserQuietInstCmd=\r\n"
        "SourceFiles=SourceFiles\r\n"
        "[Strings]\r\n"
        "InstallPrompt=\r\n"
        "DisplayLicense=\r\n"
        "FinishMessage=\r\n"
        f"{file_entries}\r\n"
        "[SourceFiles]\r\n"
        f"SourceFiles0={source_dir}\r\n"
        "[SourceFiles0]\r\n"
        f"{file_refs}\r\n"
    )
    return sed_text.encode("ascii", errors="replace")


def _write_windows_batch_files(stage_dir: Path, manifest: dict[str, Any]) -> None:
    entry = manifest.get("entry", {})
    engine_exe = entry.get("engine", "optifi-core-engine.exe")
    app_exe = entry.get("app", "optifi-app-rust.exe")
    flasher_exe = entry.get("flasher", "optifi-flash.exe")
    fw_bin = entry.get("firmware", "")
    display_name = manifest.get("display_name", "OptiFi Bridge")
    artifact_id = manifest.get("artifact_id", "optifi")

    run_bat = (
        "@echo off\r\n"
        "setlocal enabledelayedexpansion\r\n"
        "cd /d \"%~dp0\"\r\n"
        "net session >nul 2>&1\r\n"
        "if %errorlevel% neq 0 (\r\n"
        "  if \"%~1\"==\"\" (\r\n"
        "    powershell -NoProfile -ExecutionPolicy Bypass -Command \"Start-Process -FilePath '%~f0' -Verb RunAs -Wait\"\r\n"
        "  ) else (\r\n"
        "    powershell -NoProfile -ExecutionPolicy Bypass -Command \"Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs -Wait\"\r\n"
        "  )\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "if /I \"%~1\"==\"--flash\" (\r\n"
        "  call \"%~dp0OptiFi-Flash.bat\" %2 %3 %4 %5 %6\r\n"
        "  exit /b %errorlevel%\r\n"
        ")\r\n"
        f"set \"ENGINE_EXE=host\\{engine_exe}\"\r\n"
        "set \"ENGINE_DIR=%CD%\\host\"\r\n"
        f"if not exist \"%ENGINE_EXE%\" (\r\n"
        f"  set \"ENGINE_EXE={engine_exe}\"\r\n"
        "  set \"ENGINE_DIR=%CD%\"\r\n"
        ")\r\n"
        f"set \"APP_EXE=host\\{app_exe}\"\r\n"
        f"if not exist \"%APP_EXE%\" set \"APP_EXE={app_exe}\"\r\n"
        "if not exist logs mkdir logs\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command \""
        "$p = Start-Process -FilePath '%CD%\\%ENGINE_EXE%' -ArgumentList '--oflog','%CD%\\logs\\session.oflog' -WorkingDirectory '%ENGINE_DIR%' -RedirectStandardOutput '%CD%\\logs\\engine.log' -RedirectStandardError '%CD%\\logs\\engine.err.log' -WindowStyle Minimized -PassThru; "
        "Start-Sleep -Seconds 2; "
        "if ($p.HasExited) { Write-Host '[ERROR] core/engine exited prematurely (code ' $p.ExitCode ').' -ForegroundColor Red; exit 1 }; "
        "$p.Id | Out-File -FilePath '%CD%\\logs\\engine.pid' -Encoding ascii -NoNewline\"\r\n"
        "if %errorlevel% neq 0 (\r\n"
        "  if exist logs\\engine.log type logs\\engine.log\r\n"
        "  if exist logs\\engine.err.log type logs\\engine.err.log\r\n"
        "  pause\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command \""
        "$a = Start-Process -FilePath '%CD%\\%APP_EXE%' -WorkingDirectory '%ENGINE_DIR%' -RedirectStandardOutput '%CD%\\logs\\app.log' -RedirectStandardError '%CD%\\logs\\app.err.log' -PassThru -Wait; "
        "if ($a.ExitCode -ne 0 -and (Test-Path '%CD%\\logs\\app.err.log')) { Get-Content '%CD%\\logs\\app.err.log' }\"\r\n"
        f"taskkill /im \"{engine_exe}\" /f >nul 2>&1\r\n"
        "if exist logs\\engine.pid del /f /q logs\\engine.pid >nul 2>&1\r\n"
        "call \"%~dp0OptiFi-Cleanup.bat\" noprompt\r\n"
        "exit /b 0\r\n"
    )

    flash_bat = (
        "@echo off\r\n"
        "setlocal\r\n"
        "cd /d \"%~dp0\"\r\n"
        f"set \"FLASHER_EXE=host\\{flasher_exe}\"\r\n"
        f"if not exist \"%FLASHER_EXE%\" set \"FLASHER_EXE={flasher_exe}\"\r\n"
        f"set \"FW_BIN=firmware\\{fw_bin}\"\r\n"
        f"if not exist \"%FW_BIN%\" set \"FW_BIN={fw_bin}\"\r\n"
        "if not exist logs mkdir logs\r\n"
        "echo [FLASH] Candidate serial ports:\r\n"
        "\"%FLASHER_EXE%\" --list-ports\r\n"
        "echo [FLASH] Tip: if auto-sync fails, hold BOOT, tap RST, and pass --no-reset (or --port COMx).\r\n"
        "\"%FLASHER_EXE%\" --bin \"%FW_BIN%\" --baud 460800 %* 2>&1\r\n"
        "set \"FLASH_RC=%errorlevel%\"\r\n"
        "if %FLASH_RC% neq 0 (\r\n"
        "  echo [FLASH] Native flasher exited with code %FLASH_RC%.\r\n"
        "  pause\r\n"
        "  exit /b %FLASH_RC%\r\n"
        ")\r\n"
        "echo [FLASH] Complete.\r\n"
        "if \"%~1\"==\"\" pause\r\n"
    )

    cleanup_bat = (
        "@echo off\r\n"
        "setlocal\r\n"
        "if /I not \"%~1\"==\"noprompt\" (\r\n"
        "  net session >nul 2>&1\r\n"
        "  if %errorlevel% neq 0 (\r\n"
        "    powershell -NoProfile -ExecutionPolicy Bypass -Command \"Start-Process -FilePath '%~f0' -Verb RunAs\"\r\n"
        "    exit /b 0\r\n"
        "  )\r\n"
        ")\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command \""
        "Get-NetRoute -DestinationPrefix '8.8.8.8/32' -ErrorAction SilentlyContinue | Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue; "
        "$a=Get-NetAdapter | Where-Object { $_.InterfaceDescription -like 'OptiFi Tunnel*' -or $_.Name -like 'OptiFi*' } -ErrorAction SilentlyContinue; "
        "if ($a) { Get-NetRoute -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue; "
        "Set-DnsClientServerAddress -InterfaceIndex $a.ifIndex -ResetServerAddresses -ErrorAction SilentlyContinue }; "
        "Clear-DnsClientCache -ErrorAction SilentlyContinue\"\r\n"
        "ipconfig /flushdns >nul 2>&1\r\n"
    )

    (stage_dir / "OptiFi-RunAndPlay.bat").write_bytes(run_bat.encode("ascii", errors="replace"))
    (stage_dir / "OptiFi-Flash.bat").write_bytes(flash_bat.encode("ascii", errors="replace"))
    (stage_dir / "OptiFi-Cleanup.bat").write_bytes(cleanup_bat.encode("ascii", errors="replace"))

    flat_names = sorted(
        p.name
        for p in stage_dir.rglob("*")
        if p.is_file() and p.parent.name in (stage_dir.name, "host", "firmware")
    )
    (stage_dir / "iexpress_build.sed").write_bytes(
        _render_iexpress_sed(
            source_dir=stage_dir,
            target_exe=Path(f"{artifact_id}.exe"),
            file_names=flat_names,
            display_name=display_name,
        )
    )


def package_standalone_bundle(
    stage_dir: Path,
    manifest: dict[str, Any],
    out_dir: Path,
) -> list[Path]:
    """Build zero-dependency Run-and-Play standalone distribution artifact(s)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    target_os = manifest.get("os", "linux")
    artifact_id = manifest.get("artifact_id", "optifi-bundle")
    display_name = manifest.get("display_name", "OptiFi Bridge")
    outputs: list[Path] = []

    if target_os == "windows":
        with tempfile.TemporaryDirectory(prefix="optifi_win_sa_") as tmp:
            tmp_path = Path(tmp)
            work = tmp_path / artifact_id
            shutil.copytree(stage_dir, work)
            _write_windows_batch_files(work, manifest)

            zip_path = out_dir / f"{artifact_id}-win64.zip"
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                for p in sorted(work.rglob("*")):
                    if p.is_file():
                        zf.write(p, Path(artifact_id) / p.relative_to(work))
            zip_sha = zip_path.with_suffix(".zip.sha256")
            zip_sha.write_text(f"{_sha256_file(zip_path)}  {zip_path.name}\n", encoding="utf-8")
            outputs.append(zip_path)

            if os.name == "nt" and shutil.which("iexpress.exe"):
                flat_dir = tmp_path / "iexpress_flat"
                flat_dir.mkdir(parents=True, exist_ok=True)
                flat_files: list[str] = []
                for p in sorted(work.rglob("*")):
                    if p.is_file() and p.name != "iexpress_build.sed":
                        if p.parent.name in (work.name, "host", "firmware"):
                            shutil.copy2(p, flat_dir / p.name)
                            flat_files.append(p.name)
                exe_path = out_dir / f"{artifact_id}.exe"
                sed_file = flat_dir / "iexpress_build.sed"
                sed_file.write_bytes(
                    _render_iexpress_sed(
                        source_dir=flat_dir,
                        target_exe=exe_path,
                        file_names=sorted(set(flat_files)),
                        display_name=display_name,
                    )
                )
                subprocess.run(["iexpress.exe", "/N", "/Q", str(sed_file)], cwd=flat_dir, check=True)
                if exe_path.exists():
                    exe_path.with_suffix(".exe.sha256").write_text(
                        f"{_sha256_file(exe_path)}  {exe_path.name}\n",
                        encoding="utf-8",
                    )
                    outputs.append(exe_path)
        return outputs

    # Linux single-file self-extracting .run executable
    entry = manifest.get("entry", {})
    network = manifest.get("network", {})
    usb = manifest.get("usb", {})

    with tempfile.TemporaryDirectory(prefix="optifi_linux_sa_") as tmp:
        work = Path(tmp) / "payload"
        shutil.copytree(stage_dir, work)
        install_dir = work / "install"
        install_dir.mkdir(parents=True, exist_ok=True)

        engine_name = entry.get("engine", "optifi-core-engine")
        app_name = entry.get("app", "optifi-app-rust")
        adapter_name = network.get("linux_adapter", "optifi0")
        ipc_sock = network.get("linux_ipc_path", "/tmp/optifi.sock")
        gateway_ip = network.get("gateway_ip", "10.137.137.2")
        vid_hex = usb.get("vid", "303A")
        pid_hex = usb.get("pid", "4001")
        display_name = manifest.get("display_name", "OptiFi Control")

        cleanup_p = install_dir / "optifi-cleanup.sh"
        cleanup_p.write_text(
            render_systemd_cleanup_script(adapter_name, ipc_sock, gateway_ip),
            encoding="utf-8",
        )
        os.chmod(cleanup_p, 0o755)

        (install_dir / "optifi-engine.service").write_text(
            render_systemd_service(DEFAULT_INSTALL_ROOT, engine_name, DEFAULT_LOG_DIR),
            encoding="utf-8",
        )
        (install_dir / "99-optifi-usb.rules").write_text(
            render_udev_rule(vid_hex, pid_hex, SERVICE_NAME),
            encoding="utf-8",
        )
        launcher_p = install_dir / "optifi"
        launcher_p.write_text(render_ui_launcher(DEFAULT_INSTALL_ROOT, app_name), encoding="utf-8")
        os.chmod(launcher_p, 0o755)
        (install_dir / "optifi.desktop").write_text(
            render_desktop_entry(DEFAULT_BIN_LINK, series_display=display_name),
            encoding="utf-8",
        )

        tar_xz = Path(tmp) / "payload.tar.xz"
        with lzma.open(tar_xz, "wb", preset=6) as xz_f:
            with tarfile.open(fileobj=xz_f, mode="w") as tf:
                for item in sorted(work.rglob("*")):
                    tf.add(item, arcname=item.relative_to(work).as_posix(), recursive=False)

        payload_sha = _sha256_file(tar_xz)
        stub_bytes = _render_linux_self_extractor_stub(manifest, payload_sha)

        run_path = out_dir / f"{artifact_id}.run"
        with run_path.open("wb") as out_f:
            out_f.write(stub_bytes)
            with tar_xz.open("rb") as in_f:
                shutil.copyfileobj(in_f, out_f, 1024 * 1024)
        os.chmod(run_path, 0o755)
        run_path.with_suffix(".run.sha256").write_text(
            f"{_sha256_file(run_path)}  {run_path.name}\n",
            encoding="utf-8",
        )
        outputs.append(run_path)

    return outputs
