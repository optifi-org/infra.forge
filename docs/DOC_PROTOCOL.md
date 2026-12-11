<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# OptiFi Documentation Protocol

This standard defines documentation rules across `infra/forge` and all OptiFi repositories (`core/engine`, `app/react-tauri`, `app/rust`, `firmware/esp32-s3`, `infra/forge`).

---

## 1. Core Principles

1. **Modular Concern Separation**: Separate overview, custom container protocols, module references, pending improvements, and change logs under `docs/`.
2. **Design Rationale First**: Explain Core Understanding, Why It Was Implemented, and Implementation & Usage for every module.
3. **Separate Pending Work**: Keep all unimplemented features and technical debt inside [pending_improvements.md](pending_improvements.md).
4. **Cross-Repo Naming**: Refer to sibling projects by hierarchical names (`core/engine`, `app/react-tauri`, `app/rust`, `firmware/esp32-s3`).
5. **Ground-Truth Accuracy**: Cite only verified paths, symbol names, constants, and commands.
