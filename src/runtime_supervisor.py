# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any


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


def run_synchronized_session(
    bundle_dir: Path,
    manifest: dict[str, Any],
    logs_root: Path,
    host_os: str,
    uart_port: str | None = None,
) -> Path:
    entry = manifest.get("entry", {})
    engine_name = entry.get("engine", "")
    app_name = entry.get("app", "")
    series = manifest.get("series", "optifi")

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

    try:
        engine_cmd = [str(engine_path)] if host_os == "windows" else ["sudo", str(engine_path)]
        print(f"[RUN] Starting core/engine -> {session_logs / 'engine.log'}")
        engine_proc = subprocess.Popen(engine_cmd, stdout=engine_log_f, stderr=subprocess.STDOUT)

        if host_os != "windows":
            ipc_sock = Path(manifest.get("network", {}).get("linux_ipc_path", "/tmp/optifi.sock"))
            for _ in range(150):
                if engine_proc.poll() is not None:
                    break
                if ipc_sock.exists():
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
        print("\n[RUN] Interrupt received; shutting down session...")
    finally:
        stop_event.set()
        if app_proc and app_proc.poll() is None:
            app_proc.terminate()
            app_proc.wait(timeout=5)
        if engine_proc and engine_proc.poll() is None:
            if host_os != "windows":
                subprocess.run(["sudo", "kill", "-INT", str(engine_proc.pid)], check=False)
            else:
                engine_proc.send_signal(signal.CTRL_C_EVENT)
            try:
                engine_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                engine_proc.kill()
        if uart_thread and uart_thread.is_alive():
            uart_thread.join(timeout=1.0)
        engine_log_f.close()
        app_log_f.close()
        print(f"[LOGS] Session logs stored on host at: {session_logs}")

    return session_logs
