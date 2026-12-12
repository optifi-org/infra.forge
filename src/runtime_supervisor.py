# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

SAVED_ROUTES_BACKUP = Path("/tmp/optifi_saved_routes.bak")
SAVED_RESOLV_BACKUP = Path("/tmp/optifi_resolv.bak")
GATEWAY_IP_DEFAULT = "10.137.137.2"


def _stream_serial_to_file(port: str, log_path: Path, stop_event: threading.Event) -> None:
    """Best-effort non-blocking host capture of ESP32-S3 UART logs."""
    try:
        import serial  # type: ignore

        with serial.Serial(port, 115200, timeout=0.2) as ser, log_path.open("ab") as out:
            while not stop_event.is_set():
                data = ser.read(512)
                if data:
                    out.write(data)
                    out.flush()
    except ImportError:
        if os.name != "nt" and Path(port).exists():
            with Path(port).open("rb", buffering=0) as ser, log_path.open("ab") as out:
                while not stop_event.is_set():
                    chunk = ser.read(256)
                    if chunk:
                        out.write(chunk)
                        out.flush()
                    else:
                        time.sleep(0.05)
    except Exception as exc:
        log_path.write_text(f"[LOG-COLLECTOR] UART capture stopped: {exc}\n", encoding="utf-8")


def _run_priv_cmd(args: list[str]) -> None:
    geteuid = getattr(os, "geteuid", None)
    is_root = callable(geteuid) and geteuid() == 0
    cmd = args if is_root else ["sudo", "-n", *args]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def cleanup_linux_network(adapter_name: str, ipc_sock: Path) -> None:
    """Guarantee removal of leftover virtual routes/TAP/socket and restore default route & DNS if needed."""
    _run_priv_cmd(["ip", "route", "del", "8.8.8.8/32", "dev", adapter_name])
    _run_priv_cmd(["ip", "route", "del", "default", "dev", adapter_name])
    _run_priv_cmd(["ip", "neigh", "del", GATEWAY_IP_DEFAULT, "dev", adapter_name])
    _run_priv_cmd(["resolvectl", "revert", adapter_name])

    link_probe = subprocess.run(
        ["ip", "link", "show", "dev", adapter_name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if link_probe.returncode == 0:
        _run_priv_cmd(["ip", "addr", "flush", "dev", adapter_name])
        _run_priv_cmd(["ip", "link", "set", "dev", adapter_name, "down"])
        _run_priv_cmd(["ip", "tuntap", "del", "dev", adapter_name, "mode", "tap"])

    if ipc_sock.exists():
        try:
            ipc_sock.unlink()
        except OSError:
            _run_priv_cmd(["rm", "-f", str(ipc_sock)])

    resolv_target = Path("/etc/resolv.conf")
    if not resolv_target.is_symlink():
        restored = False
        if SAVED_RESOLV_BACKUP.exists():
            bak_text = SAVED_RESOLV_BACKUP.read_text(encoding="utf-8", errors="ignore")
            if "# OptiFi daily-driver DNS" not in bak_text:
                _run_priv_cmd(["cp", "-a", str(SAVED_RESOLV_BACKUP), str(resolv_target)])
                restored = True
        if not restored and resolv_target.exists():
            cur_text = resolv_target.read_text(encoding="utf-8", errors="ignore")
            if "# OptiFi daily-driver DNS" in cur_text:
                _run_priv_cmd(["rm", "-f", str(resolv_target)])
    if SAVED_RESOLV_BACKUP.exists():
        try:
            SAVED_RESOLV_BACKUP.unlink()
        except OSError:
            _run_priv_cmd(["rm", "-f", str(SAVED_RESOLV_BACKUP)])

    if shutil.which("nmcli"):
        _run_priv_cmd(["nmcli", "general", "reload", "dns-full"])
    _run_priv_cmd(["systemctl", "try-reload-or-restart", "systemd-resolved"])

    routes_out = subprocess.run(
        ["ip", "-4", "route", "show", "default"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    active_default = any(
        line.strip() and f"dev {adapter_name}" not in line
        for line in routes_out.splitlines()
    )

    if not active_default and SAVED_ROUTES_BACKUP.exists():
        saved = SAVED_ROUTES_BACKUP.read_text(encoding="utf-8", errors="ignore").splitlines()
        for line in saved:
            parts = line.strip().split()
            if parts:
                _run_priv_cmd(["ip", "route", "replace", *parts])
        print("[CLEANUP] Restored pre-existing host default route(s).")

    if SAVED_ROUTES_BACKUP.exists():
        try:
            SAVED_ROUTES_BACKUP.unlink()
        except OSError:
            _run_priv_cmd(["rm", "-f", str(SAVED_ROUTES_BACKUP)])


def run_synchronized_session(
    bundle_dir: Path,
    manifest: dict[str, Any],
    logs_root: Path,
    host_os: str,
    uart_port: str | None = None,
) -> Path:
    entry = manifest.get("entry", {})
    network = manifest.get("network", {})
    engine_name = entry.get("engine", "")
    app_name = entry.get("app", "")
    series = manifest.get("series", "optifi")
    adapter_name = network.get("linux_adapter", "optifi0")
    ipc_sock = Path(network.get("linux_ipc_path", "/tmp/optifi.sock"))

    session_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    session_logs = logs_root / f"{series}-{session_id}"
    session_logs.mkdir(parents=True, exist_ok=True)

    engine_path = bundle_dir / "host" / engine_name if engine_name else None
    app_path = bundle_dir / "host" / app_name if app_name else None

    if not engine_path or not engine_path.exists():
        raise FileNotFoundError(f"Engine binary missing from bundle: {engine_path}")

    stop_event = threading.Event()
    uart_thread: threading.Thread | None = None
    if uart_port:
        uart_log = session_logs / "firmware-uart.log"
        print(f"[LOGS] Capturing ESP32-S3 UART logs -> {uart_log}")
        uart_thread = threading.Thread(
            target=_stream_serial_to_file,
            args=(uart_port, uart_log, stop_event),
            daemon=True,
        )
        uart_thread.start()

    engine_log_f = (session_logs / "engine.log").open("wb")
    app_log_f = (session_logs / "app.log").open("wb")
    engine_proc: subprocess.Popen[bytes] | None = None
    app_proc: subprocess.Popen[bytes] | None = None

    prev_handlers: dict[int, Any] = {}
    if host_os != "windows":
        def _handle_term(signum: int, _frame: Any) -> None:
            raise KeyboardInterrupt(f"Signal {signum}")

        for sig_name in ("SIGTERM", "SIGHUP", "SIGQUIT"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                prev_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_term)

    if host_os != "windows" and shutil.which("systemctl"):
        active = subprocess.run(
            ["systemctl", "is-active", "--quiet", "optifi-engine.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if active.returncode == 0:
            print("[RUN] Stopping active optifi-engine.service for foreground deploy session...")
            stop_cmd = (
                ["systemctl", "stop", "optifi-engine.service"]
                if os.geteuid() == 0
                else ["sudo", "systemctl", "stop", "optifi-engine.service"]
            )
            subprocess.run(stop_cmd, check=False)

    try:
        oflog_path = session_logs / "session.oflog"
        engine_cmd = (
            [str(engine_path), "--oflog", str(oflog_path)]
            if host_os == "windows"
            else ["sudo", str(engine_path), "--oflog", str(oflog_path)]
        )
        print(f"[RUN] Starting core/engine -> {session_logs / 'engine.log'}")
        print(f"[LOGS] Binary telemetry (.oflog) -> {oflog_path}")
        engine_proc = subprocess.Popen(engine_cmd, stdout=engine_log_f, stderr=subprocess.STDOUT)

        if host_os != "windows":
            for _ in range(150):
                if engine_proc.poll() is not None or ipc_sock.exists():
                    break
                time.sleep(0.2)
        else:
            time.sleep(1.5)

        if app_path and app_path.exists():
            print(f"[RUN] Starting UI ({app_name}) -> {session_logs / 'app.log'}")
            app_proc = subprocess.Popen([str(app_path)], stdout=app_log_f, stderr=subprocess.STDOUT)
            app_proc.wait()
        else:
            print(f"[RUN] Headless series '{series}' running. Press Ctrl+C to stop.")
            engine_proc.wait()

    except KeyboardInterrupt:
        print("\n[RUN] Shutdown requested; cleaning up processes and host network...")
    finally:
        stop_event.set()
        if app_proc and app_proc.poll() is None:
            app_proc.terminate()
            try:
                app_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                app_proc.kill()

        if engine_proc and engine_proc.poll() is None:
            if host_os != "windows":
                subprocess.run(["sudo", "-n", "kill", "-INT", str(engine_proc.pid)], check=False)
                try:
                    engine_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    subprocess.run(["sudo", "-n", "kill", "-TERM", str(engine_proc.pid)], check=False)
                    try:
                        engine_proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        subprocess.run(["sudo", "-n", "kill", "-KILL", str(engine_proc.pid)], check=False)
                        engine_proc.kill()
            else:
                engine_proc.send_signal(signal.CTRL_C_EVENT)
                try:
                    engine_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    engine_proc.kill()

        if host_os != "windows":
            cleanup_linux_network(adapter_name, ipc_sock)
            for sig, handler in prev_handlers.items():
                signal.signal(sig, handler)

        if uart_thread and uart_thread.is_alive():
            uart_thread.join(timeout=1.0)
        engine_log_f.close()
        app_log_f.close()
        print(f"[LOGS] Session logs stored on host at: {session_logs}")
        print(f"[LOGS] Inspect binary log: ./forge.sh logs --file {session_logs / 'session.oflog'}")

    return session_logs
