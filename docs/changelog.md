<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# OptiFi Forge Changelog

## Initial Implementation
- Created `infra/forge` (`optifi-org/infra.forge`) with component registry (`configs/components/*.toml`), build series (`velocity`, `nebula`, `phantom`), and tuning profiles (`balanced`, `performance`, `battery`).
- Implemented `OptiContainerArchiver` (`.ofpkg` `OPTF` v1 container with LZMA2 + `AES-256-GCM` / `AES-256-CBC + HMAC-SHA256` + AAD metadata) and optional `SevenZipArchiver` (`.7z`).
- Implemented `CmakeDriver`, `EspIdfDriver` (with `esptool merge_bin`), `CargoDriver`, `TauriDriver`, `flasher.py`, `runtime_supervisor.py`, `tests/test_forge.py`, and modular `docs/`.
