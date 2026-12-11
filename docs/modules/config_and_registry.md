<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# Configuration & Component Registry Modules

> Covers [config_loader.py](../../src/config_loader.py), [repo_fetcher.py](../../src/repo_fetcher.py), and [validator.py](../../src/validator.py).

---

## 1. `config_loader.py`
- `ComponentSpec`, `ForgeContext`: Immutable dataclasses capturing resolved series, profile, OS/arch, build counter, components, network, USB, packager, and secrets.
- `load_forge_context(forge_root, series_name, profile_name, target_os, build_number)`: Merges `configs/series/*.toml`, `configs/profiles/*.toml`, `configs/components/*.toml`, and `configs/secrets.local.toml` + env overrides (`OPTIFI_WIFI_SSID`, `OPTIFI_WIFI_PASSWORD`, `OPTIFI_ARCHIVE_KEY`, `OPTIFI_UART_PORT`).
- `peek_next_build_number` / `commit_build_number`: Uses `GITHUB_RUN_NUMBER` in CI or increments `.forge/build_counter` locally only on successful builds.

## 2. `repo_fetcher.py`
- `resolve_component_dir(ctx, comp, use_fetch, ref_override)`: Resolves local sibling directories by default, or clones/updates pinned GitHub refs into `.work/<component_id>` when `--fetch` is passed.
- `get_repo_head_sha(repo_dir)` & `compute_bundle_short_hash(component_shas, profile_name)`: Computes deterministic 7-character bundle hashes.

## 3. `validator.py`
- `validate_context(ctx)`: Enforces target OS compatibility across all components, requires exactly one `engine` component, validates USB and network keys (`static_ip != gateway_ip`), and emits non-fatal warnings for missing optional secrets.
