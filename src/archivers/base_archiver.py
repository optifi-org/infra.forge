# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


class BaseArchiver(ABC):
    extension: str = ""

    @abstractmethod
    def pack(
        self,
        source_dir: Path,
        output_file: Path,
        metadata: dict[str, Any],
        passphrase: str | None = None,
        dict_mb: int = 16,
    ) -> Path:
        raise NotImplementedError

    @abstractmethod
    def unpack(
        self,
        archive_file: Path,
        dest_dir: Path,
        passphrase: str | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def inspect(self, archive_file: Path) -> dict[str, Any]:
        raise NotImplementedError
