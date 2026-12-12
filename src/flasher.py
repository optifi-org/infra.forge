# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import time
from pathlib import Path


def detect_serial_port(host_os: str, configured_port: str | None = None) -> str:
    if configured_port:
        return configured_port

    if host_os == "windows":
        res = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "[System.IO.Ports.SerialPort]::GetPortNames() | Select-Object -First 1",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        port = res.stdout.strip()
        if port:
            return port
    else:
        for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*"):
            matches = sorted(glob.glob(pattern))
            if matches:
                return matches[0]

    raise RuntimeError("No ESP32-S3 serial port detected. Pass --port explicitly (e.g. /dev/ttyUSB0 or COM3).")


def build_esptool_flash_command(
    firmware_bin: Path,
    port: str,
    baud: int = 921600,
    chip: str = "esp32s3",
    no_reset: bool = False,
) -> list[str]:
    if shutil.which("esptool.py"):
        cmd = ["esptool.py"]
    else:
        cmd = ["python3" if os.name != "nt" else "python", "-m", "esptool"]

    cmd.extend(["--chip", chip, "--port", port, "--baud", str(baud)])
    if no_reset:
        cmd.extend(["--before", "no_reset"])
    cmd.extend(["write_flash", "-z", "0x0", str(firmware_bin)])
    return cmd


def build_native_flash_command(
    flasher_bin: Path,
    firmware_bin: Path,
    port: str,
    baud: int = 460800,
    no_reset: bool = False,
) -> list[str]:
    cmd = [
        str(flasher_bin),
        "--bin",
        str(firmware_bin),
        "--port",
        port,
        "--baud",
        str(baud),
    ]
    if no_reset:
        cmd.append("--no-reset")
    return cmd


def flash_merged_firmware(
    firmware_bin: Path,
    port: str,
    baud: int = 921600,
    chip: str = "esp32s3",
    no_reset: bool = False,
    flasher_bin: Path | None = None,
) -> None:
    if not firmware_bin.exists():
        raise FileNotFoundError(f"Firmware binary not found: {firmware_bin}")

    if flasher_bin and flasher_bin.exists():
        native_baud = 460800 if baud == 921600 else baud
        cmd = build_native_flash_command(
            flasher_bin=flasher_bin,
            firmware_bin=firmware_bin,
            port=port,
            baud=native_baud,
            no_reset=no_reset,
        )
        print(f"[FLASH] Writing {firmware_bin.name} via native {flasher_bin.name} to {port} @ {native_baud}...")
        subprocess.run(cmd, check=True)
        return

    cmd = build_esptool_flash_command(
        firmware_bin=firmware_bin,
        port=port,
        baud=baud,
        chip=chip,
        no_reset=no_reset,
    )

    print(f"[FLASH] Writing {firmware_bin.name} to {port} @ {baud}...")
    subprocess.run(cmd, check=True)


def wait_for_native_usb(
    host_os: str,
    vid: str = "303A",
    pid: str = "4001",
    timeout_sec: int = 15,
) -> bool:
    vid_clean = vid.lower().replace("0x", "")
    pid_clean = pid.lower().replace("0x", "")
    target_id = f"{vid_clean}:{pid_clean}"
    deadline = time.monotonic() + timeout_sec

    print(f"[USB] Waiting for ESP32-S3 Native USB ({target_id}) enumeration...")
    while time.monotonic() < deadline:
        if host_os == "windows":
            res = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    f"Get-PnpDevice -PresentOnly | Where-Object {{ $_.InstanceId -match 'VID_{vid_clean.upper()}&PID_{pid_clean.upper()}' }}",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.stdout.strip():
                print("[USB] Native USB bridge enumerated.")
                return True
        else:
            if shutil.which("lsusb"):
                res = subprocess.run(["lsusb"], capture_output=True, text=True, check=False)
                if target_id in res.stdout.lower():
                    print("[USB] Native USB bridge enumerated.")
                    return True
        time.sleep(0.5)

    print("[USB] Warning: Native USB device did not enumerate within timeout (check Native USB cable).")
    return False
