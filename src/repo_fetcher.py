# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from config_loader import ComponentSpec, ForgeContext


def _run_git(repo_dir: Path, args: list[str]) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def resolve_component_dir(
    ctx: ForgeContext,
    comp: ComponentSpec,
    use_fetch: bool = False,
    ref_override: str | None = None,
) -> Path:
    if not use_fetch:
        local_dir = (ctx.forge_root / comp.local_path).resolve()
        if not local_dir.exists():
            raise FileNotFoundError(
                f"Local repository for '{comp.component_id}' not found at {local_dir}. "
                "Pass --fetch to clone from GitHub."
            )
        return local_dir

    work_dir = ctx.forge_root / ".work" / comp.component_id
    target_ref = ref_override or comp.default_ref
    if not work_dir.exists():
        work_dir.parent.mkdir(parents=True, exist_ok=True)
        print(f"[FETCH] Cloning {comp.repo_url} ({target_ref}) -> {work_dir}")
        subprocess.run(
            ["git", "clone", "--branch", target_ref, comp.repo_url, str(work_dir)],
            check=True,
        )
    else:
        print(f"[FETCH] Updating {comp.component_id} ({target_ref})...")
        subprocess.run(["git", "-C", str(work_dir), "fetch", "--all", "--tags"], check=True)
        subprocess.run(["git", "-C", str(work_dir), "checkout", target_ref], check=True)
        subprocess.run(["git", "-C", str(work_dir), "pull", "--ff-only"], check=False)

    return work_dir.resolve()


def get_repo_head_sha(repo_dir: Path) -> str:
    try:
        return _run_git(repo_dir, ["rev-parse", "HEAD"])
    except subprocess.CalledProcessError:
        return "0" * 40


def compute_bundle_short_hash(component_shas: dict[str, str], profile_name: str) -> str:
    digest = hashlib.sha256()
    for comp_id in sorted(component_shas.keys()):
        digest.update(f"{comp_id}:{component_shas[comp_id]}\n".encode("utf-8"))
    digest.update(f"profile:{profile_name}\n".encode("utf-8"))
    return digest.hexdigest()[:7]
