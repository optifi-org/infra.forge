<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# Flasher & Host Runtime Supervisor

> Covers [flasher.py](../../src/flasher.py), [runtime_supervisor.py](../../src/runtime_supervisor.py), and [forge.py](../../src/forge.py).

---

## 1. `flasher.py`
- `detect_serial_port(host_os, configured_port)`: Auto-probes `/dev/ttyUSB*` / `/dev/ttyACM*` on Linux or `SerialPort::GetPortNames()` on Windows.
- `flash_merged_firmware(firmware_bin, port, baud, chip)`: Executes `esptool` `write_flash -z 0x0 <merged.bin>`.
- `wait_for_native_usb(host_os, vid, pid, timeout_sec)`: Polls `lsusb` (Linux) or `Get-PnpDevice` (Windows) until ESP32-S3 Native USB (`303A:4001`) enumerates after hard reset.

## 2. `runtime_supervisor.py`
- `run_synchronized_session(bundle_dir, manifest, logs_root, host_os, uart_port)`:
  - Creates host log directory `logs/<series>-<timestamp>/`.
  - Spawns background UART serial capture (`firmware-uart.log`) if `uart_port` is provided.
  - Starts `core/engine` (elevated via `sudo` on Linux) -> `engine.log`, waits for IPC socket/pipe readiness, launches matched UI (`app/rust` or `app/react-tauri`) -> `app.log`, and tears down child processes cleanly on exit.

## 3. CLI (`forge.py`)
Subcommands: `list`, `validate`, `build`, `inspect`, `flash`, `deploy`.
`flash` and `deploy` unpack `.ofpkg` into a `0700` `TemporaryDirectory` that is wiped automatically on exit.
