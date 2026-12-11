# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from config_loader import ComponentSpec, ForgeContext


@dataclass
class BuildArtifactResult:
    component_id: str
    role: str
    host_files: list[Path] = field(default_factory=list)
    firmware_merged_bin: Path | None = None
    firmware_parts: list[Path] = field(default_factory=list)


class BaseDriver(ABC):
    @abstractmethod
    def build(
        self,
        ctx: ForgeContext,
        comp: ComponentSpec,
        repo_dir: Path,
        cache_dir: Path,
        skip_tests: bool = False,
    ) -> BuildArtifactResult:
        raise NotImplementedError
