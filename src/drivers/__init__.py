# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from drivers.base_driver import BaseDriver, BuildArtifactResult
from drivers.cargo_driver import CargoDriver
from drivers.cmake_driver import CmakeDriver
from drivers.idf_driver import EspIdfDriver
from drivers.tauri_driver import TauriDriver

DRIVER_REGISTRY: dict[str, type[BaseDriver]] = {
    "cmake": CmakeDriver,
    "esp_idf": EspIdfDriver,
    "cargo": CargoDriver,
    "tauri": TauriDriver,
}


def get_driver(driver_name: str) -> BaseDriver:
    cls = DRIVER_REGISTRY.get(driver_name)
    if not cls:
        raise KeyError(
            f"Unsupported toolchain driver '{driver_name}'. Registered drivers: {sorted(DRIVER_REGISTRY)}"
        )
    return cls()


__all__ = [
    "BaseDriver",
    "BuildArtifactResult",
    "CargoDriver",
    "CmakeDriver",
    "EspIdfDriver",
    "TauriDriver",
    "DRIVER_REGISTRY",
    "get_driver",
]
