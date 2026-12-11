<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# OptiFi Forge (`infra/forge`)

**OptiFi Forge** (`infra/forge`, GitHub `optifi-org/infra.forge`) is the scalable multi-repository build, packaging, ESP32-S3 flashing, and synchronized host runtime orchestrator for the OptiFi stack.

## Build Series

| Series | Components | Primary Role |
| :--- | :--- | :--- |
| **`velocity`** | `app/rust` + `core/engine` + `firmware/esp32-s3` | Pure-Rust GPU dashboard + C++ engine + ESP32-S3 firmware |
| **`nebula`** | `app/react-tauri` + `core/engine` + `firmware/esp32-s3` | Tauri/React dashboard + C++ engine + ESP32-S3 firmware |
| **`phantom`** | `core/engine` + `firmware/esp32-s3` | Headless daemon + ESP32-S3 firmware |

Artifacts follow the universal naming convention:
`<series>-<os>-<build_number>-<short_hash>.ofpkg` (e.g., `velocity-linux-0001-a1b2c3d.ofpkg`, `velocity-windows-0001-a1b2c3d.ofpkg`).

## Quick Start

```bash
# 1. Copy secrets template (optional Wi-Fi & archive key overrides)
cp configs/secrets.example.toml configs/secrets.local.toml

# 2. List series and validate workspace
./forge.sh list
./forge.sh validate --series velocity --profile balanced

# 3. Build & package into encrypted .ofpkg
./forge.sh build --series velocity --profile performance

# 4. Inspect metadata without full decryption
./forge.sh inspect dist/velocity-linux-0001-*.ofpkg

# 5. Flash ESP32-S3 + launch engine & UI with host log collection
./forge.sh deploy --artifact dist/velocity-linux-0001-*.ofpkg --port /dev/ttyUSB0
```

On Windows PowerShell, use `.\forge.ps1` with identical subcommands.

## Documentation

- [Documentation Protocol](docs/DOC_PROTOCOL.md)
- [System Overview](docs/overview.md)
- [Custom `.ofpkg` Format & Protocols](docs/protocols/ofpkg_format.md)
- Module References:
  - [Configuration & Component Registry](docs/modules/config_and_registry.md)
  - [Toolchain Drivers, Archivers & Packager](docs/modules/drivers_and_packager.md)
  - [Flasher & Host Runtime Supervisor](docs/modules/flasher_and_supervisor.md)
- [Changelog](docs/changelog.md)
- [Pending Improvements](docs/pending_improvements.md)
