# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import platform
try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11 (e.g., ESP-IDF v5.3 container Python 3.10)
    import tomli as tomllib  # type: ignore[no-redef]
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ComponentSpec:
    component_id: str
    role: str
    repo_url: str
    default_ref: str
    local_path: str
    driver: str
    supported_os: tuple[str, ...]
    artifacts: dict[str, list[str]] = field(default_factory=dict)
    firmware: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ForgeContext:
    forge_root: Path
    target_os: str
    arch: str
    series_name: str
    series_display: str
    version: str
    profile_name: str
    build_number: int
    components: list[ComponentSpec]
    network: dict[str, Any]
    usb: dict[str, Any]
    packager: dict[str, Any]
    profile: dict[str, Any]
    secrets: dict[str, Any]


def detect_host_os() -> str:
    sys_name = platform.system().lower()
    if "windows" in sys_name or sys_name.startswith("msys") or sys_name.startswith("cygwin"):
        return "windows"
    return "linux"


def detect_host_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64"):
        return "x86_64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    return machine or "x86_64"


def _load_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        return tomllib.load(f)


def list_series(forge_root: Path) -> list[str]:
    series_dir = forge_root / "configs" / "series"
    return sorted(p.stem for p in series_dir.glob("*.toml"))


def list_profiles(forge_root: Path) -> list[str]:
    prof_dir = forge_root / "configs" / "profiles"
    return sorted(p.stem for p in prof_dir.glob("*.toml"))


def list_components(forge_root: Path) -> list[str]:
    comp_dir = forge_root / "configs" / "components"
    return sorted(p.stem for p in comp_dir.glob("*.toml"))


def peek_next_build_number(forge_root: Path) -> int:
    ci_num = os.environ.get("GITHUB_RUN_NUMBER")
    if ci_num and ci_num.isdigit():
        return int(ci_num)
    counter_file = forge_root / ".forge" / "build_counter"
    if counter_file.exists():
        raw = counter_file.read_text(encoding="utf-8").strip()
        if raw.isdigit():
            return int(raw) + 1
    return 1


def commit_build_number(forge_root: Path, build_number: int) -> None:
    counter_file = forge_root / ".forge" / "build_counter"
    counter_file.parent.mkdir(parents=True, exist_ok=True)
    counter_file.write_text(f"{build_number}\n", encoding="utf-8")


def load_secrets(forge_root: Path) -> dict[str, Any]:
    local_secrets = forge_root / "configs" / "secrets.local.toml"
    data: dict[str, Any] = _load_toml(local_secrets) if local_secrets.exists() else {}

    wifi = dict(data.get("wifi", {}))
    if os.environ.get("OPTIFI_WIFI_SSID"):
        wifi["ssid"] = os.environ["OPTIFI_WIFI_SSID"]
    if os.environ.get("OPTIFI_WIFI_PASSWORD"):
        wifi["password"] = os.environ["OPTIFI_WIFI_PASSWORD"]

    security = dict(data.get("security", {}))
    if os.environ.get("OPTIFI_ARCHIVE_KEY"):
        security["archive_key"] = os.environ["OPTIFI_ARCHIVE_KEY"]

    device = dict(data.get("device", {}))
    if os.environ.get("OPTIFI_UART_PORT"):
        device["uart_port"] = os.environ["OPTIFI_UART_PORT"]

    return {"wifi": wifi, "security": security, "device": device}


def load_component(forge_root: Path, component_id: str) -> ComponentSpec:
    comp_path = forge_root / "configs" / "components" / f"{component_id}.toml"
    if not comp_path.exists():
        raise FileNotFoundError(f"Unknown component config: {comp_path}")

    raw = _load_toml(comp_path)
    meta = raw["component"]
    return ComponentSpec(
        component_id=meta["id"],
        role=meta["role"],
        repo_url=meta["repo_url"],
        default_ref=meta.get("default_ref", "main"),
        local_path=meta["local_path"],
        driver=meta["driver"],
        supported_os=tuple(meta.get("supported_os", ["linux", "windows"])),
        artifacts=raw.get("artifacts", {}),
        firmware=raw.get("firmware", {}),
    )


def load_forge_context(
    forge_root: Path,
    series_name: str,
    profile_name: str = "balanced",
    target_os: str | None = None,
    build_number: int | None = None,
) -> ForgeContext:
    series_path = forge_root / "configs" / "series" / f"{series_name}.toml"
    if not series_path.exists():
        raise FileNotFoundError(f"Unknown series config: {series_path}")

    profile_path = forge_root / "configs" / "profiles" / f"{profile_name}.toml"
    if not profile_path.exists():
        raise FileNotFoundError(f"Unknown profile config: {profile_path}")

    series_raw = _load_toml(series_path)
    profile_raw = _load_toml(profile_path)
    series_meta = series_raw["series"]

    components = [
        load_component(forge_root, comp_id)
        for comp_id in series_meta["components"]
    ]

    resolved_os = (target_os or detect_host_os()).lower()
    resolved_build = build_number if build_number is not None else peek_next_build_number(forge_root)

    return ForgeContext(
        forge_root=forge_root,
        target_os=resolved_os,
        arch=detect_host_arch(),
        series_name=series_meta["name"],
        series_display=series_meta.get("display_name", series_meta["name"]),
        version=series_meta.get("version", "0.1.0"),
        profile_name=profile_raw["profile"]["name"],
        build_number=resolved_build,
        components=components,
        network=series_raw.get("network", {}),
        usb=series_raw.get("usb", {}),
        packager=series_raw.get("packager", {}),
        profile=profile_raw["profile"],
        secrets=load_secrets(forge_root),
    )
