# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

from config_loader import ForgeContext


class ValidationError(RuntimeError):
    pass


def validate_context(
    ctx: ForgeContext,
    require_archive_key: bool = True,
    warn_default_wifi: bool = True,
) -> list[str]:
    warnings: list[str] = []

    if ctx.target_os not in ("linux", "windows"):
        raise ValidationError(f"Unsupported target OS '{ctx.target_os}'. Expected 'linux' or 'windows'.")

    if not ctx.components:
        raise ValidationError(f"Series '{ctx.series_name}' declares zero components.")

    roles_seen: dict[str, int] = {}
    for comp in ctx.components:
        if ctx.target_os not in comp.supported_os:
            raise ValidationError(
                f"Component '{comp.component_id}' does not support target OS '{ctx.target_os}'."
            )
        roles_seen[comp.role] = roles_seen.get(comp.role, 0) + 1

    if roles_seen.get("engine", 0) != 1:
        raise ValidationError("Every series must include exactly one 'engine' component.")

    for key in ("vid", "pid", "ep_out", "ep_in"):
        if key not in ctx.usb:
            raise ValidationError(f"Missing [usb].{key} in series '{ctx.series_name}'.")

    for key in ("static_ip", "gateway_ip", "subnet_mask"):
        if key not in ctx.network:
            raise ValidationError(f"Missing [network].{key} in series '{ctx.series_name}'.")

    if ctx.network["static_ip"] == ctx.network["gateway_ip"]:
        raise ValidationError("static_ip and gateway_ip cannot be identical.")

    wifi = ctx.secrets.get("wifi", {})
    if warn_default_wifi and not wifi.get("ssid"):
        warnings.append(
            "No custom Wi-Fi SSID configured (configs/secrets.local.toml or OPTIFI_WIFI_SSID); "
            "firmware will use its compiled default SSID."
        )

    if require_archive_key and ctx.packager.get("encrypt", True) and not ctx.secrets.get("security", {}).get("archive_key"):
        warnings.append(
            "No archive_key set in secrets.local.toml or OPTIFI_ARCHIVE_KEY; "
            "packager will prompt or require --no-encrypt."
        )

    return warnings
