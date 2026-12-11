<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# OptiFi Forge — Pending Improvements

- **Model B Embedded Flash Payload (`embed_host_payload`)**: Generate a compressed FAT/LittleFS `host_pkg` partition image from `templates/partitions_msc.csv.tmpl` and merge at `0x250000` once `firmware/esp32-s3` adds TinyUSB Composite MSC support.
- **Single-Cable USB Firmware Logging**: Forward `OPTIFI_PKT_STATUS (0x02)` log frames from `firmware/esp32-s3` through `core/engine` IPC (`MSG|FW_LOG|...`) into `runtime_supervisor.py` so UART cables are optional for log collection.
- **Cross-Compilation Support**: Add MinGW / `cargo-xwin` cross-build target options so Windows `.ofpkg` artifacts can be built from Linux CI runners.
- **Interactive Serial Monitor Option**: Add `--monitor` flag to `forge flash` launching `idf_monitor.py`.
