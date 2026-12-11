# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from config_loader import ComponentSpec, ForgeContext
from drivers.base_driver import BaseDriver, BuildArtifactResult


class CargoDriver(BaseDriver):
    def build(
        self,
        ctx: ForgeContext,
        comp: ComponentSpec,
        repo_dir: Path,
        cache_dir: Path,
        skip_tests: bool = False,
    ) -> BuildArtifactResult:
        _ = cache_dir
        manifest = repo_dir / "Cargo.toml"
        env = os.environ.copy()
        env["OPTIFI_SERIES_TITLE"] = f"{ctx.series_display} [v{ctx.version}]"

        if not skip_tests:
            print(f"[CARGO] Running tests for {comp.component_id}...")
            subprocess.run(
                ["cargo", "test", "--manifest-path", str(manifest)],
                env=env,
                check=True,
            )

        print(f"[CARGO] Building release binary for {comp.component_id}...")
        subprocess.run(
            ["cargo", "build", "--release", "--manifest-path", str(manifest)],
            env=env,
            check=True,
        )

        host_files = [
            repo_dir / rel
            for rel in comp.artifacts.get(ctx.target_os, [])
            if (repo_dir / rel).is_file()
        ]

        return BuildArtifactResult(
            component_id=comp.component_id,
            role=comp.role,
            host_files=host_files,
        )
