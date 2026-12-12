# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from runtime_supervisor import cleanup_linux_network

SERVICE_NAME = "optifi-engine.service"
DEFAULT_INSTALL_ROOT = Path("/opt/optifi")
DEFAULT_BIN_LINK = Path("/usr/local/bin/optifi")
DEFAULT_LOG_DIR = Path("/var/log/optifi")
SYSTEMD_UNIT_PATH = Path("/etc/systemd/system/optifi-engine.service")
UDEV_RULE_PATH = Path("/etc/udev/rules.d/99-optifi-usb.rules")
DESKTOP_ENTRY_PATH = Path("/usr/local/share/applications/optifi.desktop")


def _normalize_usb_hex(raw: str, default: str) -> str:
    cleaned = raw.strip().lower().removeprefix("0x").lstrip("0")
    return cleaned or default.lower()


def _normalize_usb_sysfs_hex(raw: str, default: str) -> str:
    cleaned = raw.strip().lower().removeprefix("0x").zfill(4)
    return cleaned if len(cleaned) == 4 else default.lower()


def is_usb_device_present_linux(vid_hex: str = "303A", pid_hex: str = "4001") -> bool:
    """Inspect sysfs directly to check whether the ESP32-S3 Native USB bridge is attached."""
    usb_sys = Path("/sys/bus/usb/devices")
    if not usb_sys.exists():
        return False

    want_vid = _normalize_usb_sysfs_hex(vid_hex, "303a")
    want_pid = _normalize_usb_sysfs_hex(pid_hex, "4001")
    for dev in usb_sys.iterdir():
        vid_f = dev / "idVendor"
        pid_f = dev / "idProduct"
        if not (vid_f.is_file() and pid_f.is_file()):
            continue
        try:
            vid = vid_f.read_text(encoding="utf-8", errors="ignore").strip().lower()
            pid = pid_f.read_text(encoding="utf-8", errors="ignore").strip().lower()
            if vid == want_vid and pid == want_pid:
                return True
        except OSError:
            continue
    return False


def is_systemd_service_active(service_name: str = SERVICE_NAME) -> bool:
    if os.name == "nt" or not shutil.which("systemctl"):
        return False
    res = subprocess.run(
        ["systemctl", "is-active", "--quiet", service_name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return res.returncode == 0


def render_systemd_cleanup_script(
    adapter_name: str,
    ipc_sock: str,
    gateway_ip: str = "10.137.137.2",
) -> str:
    adp = shlex.quote(adapter_name)
    sock = shlex.quote(ipc_sock)
    gw = shlex.quote(gateway_ip)
    return (
        "#!/usr/bin/env bash\n"
        "set +e\n"
        f"ADAPTER={adp}\n"
        f"IPC_SOCK={sock}\n"
        f"GW={gw}\n"
        'ip route del 8.8.8.8/32 dev "$ADAPTER" >/dev/null 2>&1 || true\n'
        'ip route del default dev "$ADAPTER" >/dev/null 2>&1 || true\n'
        'ip neigh del "$GW" dev "$ADAPTER" >/dev/null 2>&1 || true\n'
        'if command -v resolvectl >/dev/null 2>&1; then\n'
        '  resolvectl revert "$ADAPTER" >/dev/null 2>&1 || true\n'
        'fi\n'
        'if ip link show dev "$ADAPTER" >/dev/null 2>&1; then\n'
        '  ip addr flush dev "$ADAPTER" >/dev/null 2>&1 || true\n'
        '  ip link set dev "$ADAPTER" down >/dev/null 2>&1 || true\n'
        '  ip tuntap del dev "$ADAPTER" mode tap >/dev/null 2>&1 || true\n'
        'fi\n'
        'rm -f "$IPC_SOCK" >/dev/null 2>&1 || true\n'
        'if [ ! -L /etc/resolv.conf ]; then\n'
        '  if [ -f /tmp/optifi_resolv.bak ] && ! grep -q "# OptiFi daily-driver DNS" /tmp/optifi_resolv.bak >/dev/null 2>&1; then\n'
        '    cp -a /tmp/optifi_resolv.bak /etc/resolv.conf >/dev/null 2>&1 || true\n'
        '  elif grep -q "# OptiFi daily-driver DNS" /etc/resolv.conf >/dev/null 2>&1; then\n'
        '    rm -f /etc/resolv.conf >/dev/null 2>&1 || true\n'
        '  fi\n'
        'fi\n'
        'rm -f /tmp/optifi_resolv.bak >/dev/null 2>&1 || true\n'
        'if [ -f /tmp/optifi_saved_routes.bak ]; then\n'
        '  if ! ip -4 route show default | grep -qv "dev ${ADAPTER}"; then\n'
        '    while IFS= read -r rline; do\n'
        '      [ -n "$rline" ] && ip route replace $rline >/dev/null 2>&1 || true\n'
        '    done < /tmp/optifi_saved_routes.bak\n'
        '  fi\n'
        '  rm -f /tmp/optifi_saved_routes.bak >/dev/null 2>&1 || true\n'
        'fi\n'
        'if command -v nmcli >/dev/null 2>&1; then\n'
        '  nmcli general reload dns-full >/dev/null 2>&1 || true\n'
        'fi\n'
        'systemctl try-reload-or-restart systemd-resolved >/dev/null 2>&1 || true\n'
        "exit 0\n"
    )


def render_systemd_service(
    install_root: Path,
    engine_name: str,
    log_dir: Path,
) -> str:
    engine_bin = shlex.quote((install_root / "bin" / engine_name).as_posix())
    cleanup_bin = shlex.quote((install_root / "bin" / "optifi-cleanup.sh").as_posix())
    oflog_path = shlex.quote((log_dir / "session.oflog").as_posix())
    engine_log = (log_dir / "engine.log").as_posix()
    return (
        "[Unit]\n"
        "Description=OptiFi Hardware USB Bridge Engine\n"
        "After=network-pre.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStartPre=-{cleanup_bin}\n"
        f"ExecStart={engine_bin} --oflog {oflog_path}\n"
        f"ExecStopPost=-{cleanup_bin}\n"
        "KillSignal=SIGINT\n"
        "TimeoutStopSec=6\n"
        "Restart=on-failure\n"
        "RestartSec=2\n"
        f"StandardOutput=append:{engine_log}\n"
        f"StandardError=append:{engine_log}\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def render_udev_rule(
    vid_hex: str = "303A",
    pid_hex: str = "4001",
    service_name: str = SERVICE_NAME,
    systemctl_bin: str = "/usr/bin/systemctl",
) -> str:
    vid = _normalize_usb_hex(vid_hex, "303a")
    pid = _normalize_usb_hex(pid_hex, "4001")
    product_glob = f"{vid}/{pid}/*"
    return (
        "# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.\n"
        "# Auto-start and clean-stop OptiFi engine when ESP32-S3 Native USB attaches or detaches.\n"
        f'ACTION=="add", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", ENV{{PRODUCT}}=="{product_glob}", '
        f'TAG+="systemd", ENV{{SYSTEMD_WANTS}}="{service_name}"\n'
        f'ACTION=="remove", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", ENV{{PRODUCT}}=="{product_glob}", '
        f'RUN+="{systemctl_bin} --no-block stop {service_name}"\n'
    )


def render_ui_launcher(install_root: Path, app_name: str) -> str:
    app_bin = shlex.quote((install_root / "bin" / app_name).as_posix())
    return (
        "#!/usr/bin/env bash\n"
        f'exec {app_bin} "$@"\n'
    )


def render_desktop_entry(launcher_path: Path, series_display: str = "OptiFi Control") -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={series_display}\n"
        "Comment=OptiFi ESP32-S3 Hardware USB Wi-Fi Bridge Control\n"
        f"Exec={launcher_path.as_posix()}\n"
        "Terminal=false\n"
        "Categories=Network;Utility;\n"
    )


def _priv_prefix() -> list[str]:
    return [] if os.geteuid() == 0 else ["sudo"]


def _priv_run(args: list[str], check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([*_priv_prefix(), *args], check=check)


def _priv_install_bytes(content: bytes, dest: Path, mode: str) -> None:
    with tempfile.NamedTemporaryFile("wb", prefix="optifi_inst_", delete=False) as tf:
        tf.write(content)
        tmp_path = Path(tf.name)
    try:
        _priv_run(["install", "-D", "-m", mode, str(tmp_path), str(dest)])
    finally:
        tmp_path.unlink(missing_ok=True)


def _priv_install_file(src: Path, dest: Path, mode: str) -> None:
    _priv_run(["install", "-D", "-m", mode, str(src), str(dest)])


def install_bundle(
    bundle_dir: Path,
    manifest: dict[str, Any],
    host_os: str,
    install_root: Path = DEFAULT_INSTALL_ROOT,
    log_dir: Path = DEFAULT_LOG_DIR,
    bin_link: Path = DEFAULT_BIN_LINK,
) -> None:
    if host_os == "windows":
        raise RuntimeError(
            "Plug-and-play systemd/udev installation is supported on Linux hosts only."
        )

    entry = manifest.get("entry", {})
    network = manifest.get("network", {})
    usb = manifest.get("usb", {})

    engine_name = entry.get("engine", "")
    app_name = entry.get("app", "")
    flasher_name = entry.get("flasher", "")
    adapter_name = network.get("linux_adapter", "optifi0")
    ipc_sock = network.get("linux_ipc_path", "/tmp/optifi.sock")
    gateway_ip = network.get("gateway_ip", "10.137.137.2")
    vid_hex = usb.get("vid", "303A")
    pid_hex = usb.get("pid", "4001")
    series_display = manifest.get("series_display") or f"OptiFi {manifest.get('series', 'Bridge').title()}"

    engine_src = bundle_dir / "host" / engine_name if engine_name else None
    if not engine_src or not engine_src.exists():
        raise FileNotFoundError(f"Engine binary missing from bundle: {engine_src}")
    app_src = bundle_dir / "host" / app_name if app_name else None

    if os.geteuid() != 0:
        print("[INSTALL] Elevating privileges via sudo to install systemd + udev services...")
        subprocess.run(["sudo", "-v"], check=True)

    if is_systemd_service_active(SERVICE_NAME):
        print(f"[INSTALL] Stopping running {SERVICE_NAME} before upgrade...")
        _priv_run(["systemctl", "stop", SERVICE_NAME], check=False)

    bin_dir = install_root / "bin"
    _priv_run(["install", "-d", "-m", "0755", str(bin_dir), str(log_dir)])
    _priv_install_file(engine_src, bin_dir / engine_name, "0755")

    if flasher_name:
        flasher_src = bundle_dir / "host" / flasher_name
        if flasher_src.exists():
            _priv_install_file(flasher_src, bin_dir / flasher_name, "0755")

    manifest_src = bundle_dir / "manifest.json"
    if manifest_src.exists():
        _priv_install_file(manifest_src, install_root / "manifest.json", "0644")

    if app_src and app_src.exists():
        _priv_install_file(app_src, bin_dir / app_name, "0755")
        launcher_text = render_ui_launcher(install_root, app_name)
        _priv_install_bytes(launcher_text.encode("utf-8"), bin_link, "0755")
        desktop_text = render_desktop_entry(bin_link, series_display=series_display)
        _priv_install_bytes(desktop_text.encode("utf-8"), DESKTOP_ENTRY_PATH, "0644")

    cleanup_text = render_systemd_cleanup_script(
        adapter_name=adapter_name,
        ipc_sock=ipc_sock,
        gateway_ip=gateway_ip,
    )
    _priv_install_bytes(cleanup_text.encode("utf-8"), bin_dir / "optifi-cleanup.sh", "0755")

    service_text = render_systemd_service(
        install_root=install_root,
        engine_name=engine_name,
        log_dir=log_dir,
    )
    _priv_install_bytes(service_text.encode("utf-8"), SYSTEMD_UNIT_PATH, "0644")

    systemctl_bin = shutil.which("systemctl") or "/usr/bin/systemctl"
    udev_text = render_udev_rule(
        vid_hex=vid_hex,
        pid_hex=pid_hex,
        service_name=SERVICE_NAME,
        systemctl_bin=systemctl_bin,
    )
    _priv_install_bytes(udev_text.encode("utf-8"), UDEV_RULE_PATH, "0644")

    _priv_run(["systemctl", "daemon-reload"])
    if shutil.which("udevadm"):
        _priv_run(["udevadm", "control", "--reload-rules"], check=False)

    if is_usb_device_present_linux(vid_hex, pid_hex):
        print(f"[INSTALL] ESP32-S3 Native USB ({vid_hex}:{pid_hex}) detected; starting {SERVICE_NAME}...")
        _priv_run(["systemctl", "start", SERVICE_NAME])
    else:
        print(f"[INSTALL] Ready. Plug in ESP32-S3 Native USB ({vid_hex}:{pid_hex}) to auto-start {SERVICE_NAME}.")

    print(f"[INSTALL] Installed to {install_root}")
    print(f"[INSTALL] Service logs: {log_dir / 'session.oflog'} & {log_dir / 'engine.log'}")
    if app_src and app_src.exists():
        print(f"[INSTALL] Launch UI anytime with: {bin_link.name}")


def uninstall_bundle(
    host_os: str,
    install_root: Path = DEFAULT_INSTALL_ROOT,
    log_dir: Path = DEFAULT_LOG_DIR,
    bin_link: Path = DEFAULT_BIN_LINK,
    adapter_name: str = "optifi0",
    ipc_sock: Path = Path("/tmp/optifi.sock"),
    purge_logs: bool = False,
) -> None:
    if host_os == "windows":
        raise RuntimeError(
            "Plug-and-play systemd/udev uninstallation is supported on Linux hosts only."
        )

    if os.geteuid() != 0:
        print("[UNINSTALL] Elevating privileges via sudo to remove OptiFi services...")
        subprocess.run(["sudo", "-v"], check=True)

    if shutil.which("systemctl"):
        _priv_run(["systemctl", "stop", SERVICE_NAME], check=False)
        _priv_run(["systemctl", "disable", SERVICE_NAME], check=False)

    cleanup_linux_network(adapter_name, ipc_sock)

    for target in (UDEV_RULE_PATH, SYSTEMD_UNIT_PATH, bin_link, DESKTOP_ENTRY_PATH):
        _priv_run(["rm", "-f", str(target)], check=False)

    if install_root.exists():
        _priv_run(["rm", "-rf", str(install_root)], check=False)

    if purge_logs and log_dir.exists():
        _priv_run(["rm", "-rf", str(log_dir)], check=False)

    if shutil.which("systemctl"):
        _priv_run(["systemctl", "daemon-reload"], check=False)
    if shutil.which("udevadm"):
        _priv_run(["udevadm", "control", "--reload-rules"], check=False)

    print("[UNINSTALL] Removed OptiFi plug-and-play service, udev rule, and binaries.")
