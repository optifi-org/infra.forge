<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# Toolchain Drivers, Archivers & Packager

> Covers `src/drivers/*`, `src/archivers/*`, and [packager.py](../../src/packager.py).

---

## 1. Toolchain Drivers (`src/drivers/`)
- `BaseDriver` (`base_driver.py`): Abstract `build(ctx, comp, repo_dir, cache_dir, skip_tests) -> BuildArtifactResult`.
- `DRIVER_REGISTRY` (`__init__.py`): Maps `"cmake"`, `"esp_idf"`, `"cargo"`, `"tauri"` to driver classes.
- `CmakeDriver`: Configures `core/engine` in `.cache/builds/`, injects `OPTIFI_BUILD_SERIES` and overrides, builds, runs `ctest`, and collects binaries + Windows DLLs.
- `EspIdfDriver`: Sources `$IDF_PATH/export.sh` (or `export.ps1`), generates ephemeral `sdkconfig` profile overlays, passes Wi-Fi/USB/series CMake definitions, builds `firmware/esp32-s3`, and merges bootloader + partition table + app into a single `0x0`-flashable `.bin` via `esptool merge_bin`.
- `CargoDriver`: Runs `cargo test` and `cargo build --release` for `app/rust` with `OPTIFI_SERIES_TITLE`.
- `TauriDriver`: Runs `npm run build`, `cargo test`, and `cargo build --release` for `app/react-tauri` with `VITE_OPTIFI_SERIES_TITLE`.

## 2. Archivers & Packager (`src/archivers/`, `packager.py`)
- `OptiContainerArchiver`: Implements `.ofpkg` (`OPTF` v1).
- `SevenZipArchiver`: Optional `.7z` export (`-m0=lzma2 -mx=9 -md=16m -mhe=on`).
- `package_bundle`: Stages `host/`, `firmware/`, rendered `scripts/{flash,launch}.{sh,ps1}`, and `manifest.json` (with per-file SHA-256 checksums), then packs `<series>-<os>-<build>-<hash>.ofpkg` + `.sha256`.
- `verify_and_extract_bundle`: Enforces OS compatibility (`manifest["os"] == current_os`) and verifies every extracted file's SHA-256 checksum before flashing or launching.
