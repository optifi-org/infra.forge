# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from archivers.base_archiver import BaseArchiver


class SevenZipArchiver(BaseArchiver):
    """Optional .7z export driver using 7zz/7z with LZMA2, BCJ, and AES-256 (-mhe=on)."""

    extension = ".7z"

    @staticmethod
    def _find_7z() -> str:
        for exe in ("7zz", "7z", "7za"):
            found = shutil.which(exe)
            if found:
                return found
        raise RuntimeError("7-Zip binary ('7zz' or '7z') not found in PATH.")

    def pack(
        self,
        source_dir: Path,
        output_file: Path,
        metadata: dict[str, Any],
        passphrase: str | None = None,
        dict_mb: int = 16,
    ) -> Path:
        exe = self._find_7z()
        output_file.parent.mkdir(parents=True, exist_ok=True)
        if output_file.exists():
            output_file.unlink()

        cmd = [
            exe,
            "a",
            "-t7z",
            "-m0=lzma2",
            "-mx=9",
            f"-md={max(4, dict_mb)}m",
            "-mmt=2",
        ]
        if passphrase:
            cmd.extend([f"-p{passphrase}", "-mhe=on"])
        cmd.extend([str(output_file), "."])

        subprocess.run(cmd, cwd=str(source_dir), check=True)
        meta_sidecar = output_file.with_suffix(".7z.meta.json")
        meta_sidecar.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        return output_file

    def unpack(
        self,
        archive_file: Path,
        dest_dir: Path,
        passphrase: str | None = None,
    ) -> dict[str, Any]:
        exe = self._find_7z()
        dest_dir.mkdir(parents=True, exist_ok=True)
        cmd = [exe, "x", "-y", f"-o{dest_dir}"]
        if passphrase:
            cmd.append(f"-p{passphrase}")
        cmd.append(str(archive_file))
        subprocess.run(cmd, check=True)
        manifest = dest_dir / "manifest.json"
        if manifest.exists():
            return json.loads(manifest.read_text(encoding="utf-8"))
        return {}

    def inspect(self, archive_file: Path) -> dict[str, Any]:
        meta_sidecar = archive_file.with_suffix(".7z.meta.json")
        if meta_sidecar.exists():
            return json.loads(meta_sidecar.read_text(encoding="utf-8"))
        return {"archive": archive_file.name, "size_bytes": archive_file.stat().st_size}
