# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from config_loader import ComponentSpec, ForgeContext
from drivers.base_driver import BaseDriver, BuildArtifactResult


class TauriDriver(BaseDriver):
    def build(
        self,
        ctx: ForgeContext,
        comp: ComponentSpec,
        repo_dir: Path,
        cache_dir: Path,
        skip_tests: bool = False,
    ) -> BuildArtifactResult:
        _ = cache_dir
        env = os.environ.copy()
        env["VITE_OPTIFI_SERIES_TITLE"] = f"{ctx.series_display} [v{ctx.version}]"

        npm_cmd = "npm.cmd" if ctx.target_os == "windows" else "npm"
        if not (repo_dir / "node_modules").exists():
            print(f"[TAURI] Installing npm dependencies in {repo_dir}...")
            subprocess.run([npm_cmd, "install"], cwd=str(repo_dir), env=env, check=True)

        print(f"[TAURI] Building React UI for {comp.component_id}...")
        subprocess.run([npm_cmd, "run", "build"], cwd=str(repo_dir), env=env, check=True)

        cargo_manifest = repo_dir / "src-tauri" / "Cargo.toml"
        if not skip_tests:
            print(f"[TAURI] Running Rust tests for {comp.component_id}...")
            subprocess.run(
                ["cargo", "test", "--manifest-path", str(cargo_manifest)],
                env=env,
                check=True,
            )

        print(f"[TAURI] Building release Tauri binary for {comp.component_id}...")
        subprocess.run(
            ["cargo", "build", "--release", "--manifest-path", str(cargo_manifest)],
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
