<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# OptiFi Forge — Architecture & System Overview

> Follows [DOC_PROTOCOL.md](DOC_PROTOCOL.md). For pending enhancements, see [pending_improvements.md](pending_improvements.md).

---

## 1. Core Understanding

**OptiFi Forge** (`infra/forge`, GitHub `optifi-org/infra.forge`) is the multi-repository orchestrator responsible for fetching OptiFi components, injecting coordinated series/profile configurations, compiling host and ESP32-S3 targets, packaging encrypted `.ofpkg` artifacts, flashing ESP32-S3 hardware, and collecting unified host-side session logs.

### Why `infra/forge` Was Implemented
1. **Multi-Repo Stack Coordination**: Building `velocity` (`app/rust` + `core/engine` + `firmware/esp32-s3`) or `nebula` (`app/react-tauri` + `core/engine` + `firmware/esp32-s3`) manually risks mismatched USB VID/PIDs, IPs, and IPC endpoints.
2. **Scalable Component Registry**: Components are defined declaratively in `configs/components/*.toml` and composed in `configs/series/*.toml`. Adding future repositories requires adding a TOML file rather than rewriting orchestrator code.
3. **Host Execution vs. ESP32-S3 Boundary**: `core/engine` and `app/*` execute on the host OS (because TUN/Wintun interfaces and desktop GPUs live on the host), while `firmware/esp32-s3` runs on the Xtensa MCU. `infra/forge` keeps both synchronized inside a single versioned `.ofpkg` artifact (`<series>-<os>-<build_number>-<short_hash>.ofpkg`).
4. **Host-Only Log Collection**: Capturing `engine.log`, `app.log`, and `firmware-uart.log` on the host avoids flash wear and DMA stalls on the ESP32-S3.

---

## 2. Documentation Map

- **Format & Protocol**: [protocols/ofpkg_format.md](protocols/ofpkg_format.md)
- **Modules**:
  - [modules/config_and_registry.md](modules/config_and_registry.md)
  - [modules/drivers_and_packager.md](modules/drivers_and_packager.md)
  - [modules/flasher_and_supervisor.md](modules/flasher_and_supervisor.md)
- **Planning & History**: [pending_improvements.md](pending_improvements.md), [changelog.md](changelog.md)
