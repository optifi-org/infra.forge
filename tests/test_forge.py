# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

FORGE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FORGE_ROOT / "src"))

from archivers.opti_container import OptiContainerArchiver  # noqa: E402
from config_loader import ForgeContext, list_components, list_profiles, list_series, load_forge_context  # noqa: E402
from drivers.base_driver import BuildArtifactResult  # noqa: E402
from drivers.idf_driver import write_firmware_override_header  # noqa: E402
from flasher import build_esptool_flash_command, build_native_flash_command  # noqa: E402
from forge import build_parser  # noqa: E402
from standalone_packager import package_standalone_bundle  # noqa: E402
from installer import (  # noqa: E402
    render_desktop_entry,
    render_systemd_cleanup_script,
    render_systemd_service,
    render_udev_rule,
    render_ui_launcher,
)
from oflog_reader import (  # noqa: E402
    HOST_STATS_FMT,
    LATENCY_SAMPLE_FMT,
    LOG_BIN_FMT,
    OFLOG_HEADER_FMT,
    OFLOG_MAGIC,
    OFLOG_RECORD_FMT,
    SYS_BIN_EXT_FMT,
    SYS_BIN_FMT,
    WIFI_BIN_FMT,
    format_summary_text,
    read_oflog,
)
from packager import package_bundle, verify_and_extract_bundle  # noqa: E402
from repo_fetcher import compute_bundle_short_hash  # noqa: E402
from runtime_supervisor import cleanup_linux_network  # noqa: E402
from validator import ValidationError, validate_context  # noqa: E402


class TestForge(unittest.TestCase):
    def test_registry_discovery(self) -> None:
        self.assertIn("velocity", list_series(FORGE_ROOT))
        self.assertIn("nebula", list_series(FORGE_ROOT))
        self.assertIn("phantom", list_series(FORGE_ROOT))
        self.assertIn("balanced", list_profiles(FORGE_ROOT))
        self.assertIn("core_engine", list_components(FORGE_ROOT))
        self.assertIn("app_rust", list_components(FORGE_ROOT))

    def test_context_validation_and_short_hash(self) -> None:
        ctx = load_forge_context(FORGE_ROOT, "velocity", "performance", target_os="linux", build_number=7)
        warnings = validate_context(ctx)
        self.assertIsInstance(warnings, list)
        no_warn = validate_context(ctx, require_archive_key=False, warn_default_wifi=False)
        self.assertEqual(no_warn, [])

        bad_ctx = load_forge_context(FORGE_ROOT, "velocity", "balanced", target_os="macos", build_number=1)
        with self.assertRaises(ValidationError):
            validate_context(bad_ctx)

        h1 = compute_bundle_short_hash({"a": "111", "b": "222"}, "balanced")
        h2 = compute_bundle_short_hash({"b": "222", "a": "111"}, "balanced")
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 7)

    def test_ofpkg_pack_inspect_and_verify_unencrypted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src_dir"
            src.mkdir()
            (src / "hello.txt").write_text("optifi-payload", encoding="utf-8")

            archive = tmp_path / "test.ofpkg"
            archiver = OptiContainerArchiver()
            archiver.pack(src, archive, {"series": "velocity", "os": "linux"}, passphrase=None, dict_mb=4)

            info = archiver.inspect(archive)
            self.assertEqual(info["series"], "velocity")
            self.assertFalse(info["encrypted"])
            self.assertTrue(info["compressed"])

            out = tmp_path / "out_dir"
            archiver.unpack(archive, out, passphrase=None)
            self.assertEqual((out / "hello.txt").read_text(encoding="utf-8"), "optifi-payload")

    def test_ofpkg_encrypted_roundtrip_when_backend_available(self) -> None:
        has_crypto = False
        try:
            import cryptography  # type: ignore # noqa: F401
            has_crypto = True
        except ImportError:
            has_crypto = shutil.which("openssl") is not None

        if not has_crypto:
            self.skipTest("Neither cryptography nor openssl available in test environment.")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src_dir"
            src.mkdir()
            (src / "secret.bin").write_bytes(b"\x01\x02\x03\x04optifi")

            archive = tmp_path / "enc.ofpkg"
            archiver = OptiContainerArchiver()
            archiver.pack(src, archive, {"series": "nebula", "os": "windows"}, passphrase="secret-key", dict_mb=4)

            info = archiver.inspect(archive)
            self.assertTrue(info["encrypted"])

            out_bad = tmp_path / "bad_out"
            with self.assertRaises(Exception):
                archiver.unpack(archive, out_bad, passphrase="wrong-key")

            out_ok = tmp_path / "ok_out"
            archiver.unpack(archive, out_ok, passphrase="secret-key")
            self.assertEqual((out_ok / "secret.bin").read_bytes(), b"\x01\x02\x03\x04optifi")

    def test_package_bundle_naming_and_os_guard(self) -> None:
        ctx = load_forge_context(FORGE_ROOT, "velocity", "balanced", target_os="linux", build_number=12)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_engine = tmp_path / "optifi-core-engine"
            fake_app = tmp_path / "optifi-app-rust"
            fake_fw = tmp_path / "optifi-velocity-balanced-esp32s3-v0.1.0.bin"
            fake_engine.write_bytes(b"ELF_ENGINE")
            fake_app.write_bytes(b"ELF_APP")
            fake_fw.write_bytes(b"ESP32_MERGED_BIN")

            results = [
                BuildArtifactResult(component_id="core_engine", role="engine", host_files=[fake_engine]),
                BuildArtifactResult(component_id="app_rust", role="app", host_files=[fake_app]),
                BuildArtifactResult(component_id="firmware_esp32s3", role="firmware", firmware_merged_bin=fake_fw),
            ]
            out_archive = package_bundle(
                ctx=ctx,
                short_hash="abc1234",
                component_shas={"core_engine": "1", "app_rust": "2", "firmware_esp32s3": "3"},
                results=results,
                fmt="ofpkg",
                passphrase=None,
            )
            try:
                self.assertEqual(out_archive.name, "velocity-linux-0012-abc1234.ofpkg")
                self.assertTrue(out_archive.exists())

                extract_dir = tmp_path / "extracted"
                with self.assertRaises(RuntimeError):
                    verify_and_extract_bundle(out_archive, extract_dir, current_os="windows", passphrase=None)

                extract_ok = tmp_path / "extracted_ok"
                manifest = verify_and_extract_bundle(out_archive, extract_ok, current_os="linux", passphrase=None)
                self.assertEqual(manifest["series"], "velocity")
                self.assertTrue((extract_ok / "scripts" / "flash.sh").exists())
                self.assertTrue((extract_ok / "scripts" / "launch.sh").exists())
            finally:
                if out_archive.exists():
                    out_archive.unlink()
                sha_sidecar = out_archive.with_suffix(".ofpkg.sha256")
                if sha_sidecar.exists():
                    sha_sidecar.unlink()
                shutil.rmtree(FORGE_ROOT / ".cache" / "staging" / "velocity-linux-0012-abc1234", ignore_errors=True)

    def test_flash_command_supports_no_reset_and_baud(self) -> None:
        fw = Path("/tmp/fake-fw.bin")
        cmd_default = build_esptool_flash_command(fw, port="/dev/ttyUSB0")
        self.assertNotIn("no_reset", cmd_default)
        self.assertIn("921600", cmd_default)

        cmd_manual = build_esptool_flash_command(fw, port="/dev/ttyUSB0", baud=460800, no_reset=True)
        idx = cmd_manual.index("--before")
        self.assertEqual(cmd_manual[idx + 1], "no_reset")
        self.assertIn("460800", cmd_manual)

    def test_cleanup_linux_network_removes_stale_sock_and_restores_default_route(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_sock = tmp_path / "optifi.sock"
            fake_sock.write_text("", encoding="utf-8")
            fake_bak = tmp_path / "saved_routes.bak"
            fake_bak.write_text("default via 192.168.88.1 dev wlan0 metric 600\n", encoding="utf-8")
            fake_resolv_bak = tmp_path / "saved_resolv.bak"
            fake_resolv_bak.write_text("nameserver 192.168.88.1\n", encoding="utf-8")

            calls: list[list[str]] = []

            def fake_run(cmd, **_kwargs):
                calls.append(list(cmd))
                res = mock.MagicMock()
                res.returncode = 0
                res.stdout = ""
                return res

            with (
                mock.patch("runtime_supervisor.SAVED_ROUTES_BACKUP", fake_bak),
                mock.patch("runtime_supervisor.SAVED_RESOLV_BACKUP", fake_resolv_bak),
                mock.patch("runtime_supervisor.subprocess.run", side_effect=fake_run),
            ):
                cleanup_linux_network("optifi0", fake_sock)

            self.assertFalse(fake_sock.exists())
            self.assertFalse(fake_bak.exists())
            self.assertFalse(fake_resolv_bak.exists())
            flat = [" ".join(c) for c in calls]
            self.assertTrue(any("route del default dev optifi0" in s for s in flat))
            self.assertTrue(any("neigh del 10.137.137.2 dev optifi0" in s for s in flat))
            self.assertTrue(any("resolvectl revert optifi0" in s for s in flat))
            resolv_target = Path("/etc/resolv.conf")
            if not resolv_target.is_symlink():
                self.assertTrue(any(f"cp -a {fake_resolv_bak} {resolv_target}" in s for s in flat))
            self.assertTrue(any("route replace default via 192.168.88.1 dev wlan0 metric 600" in s for s in flat))

    def test_firmware_override_header_preserves_special_characters(self) -> None:
        base_ctx = load_forge_context(FORGE_ROOT, "velocity", "performance", target_os="linux", build_number=1)
        ctx = ForgeContext(
            forge_root=base_ctx.forge_root,
            target_os=base_ctx.target_os,
            arch=base_ctx.arch,
            series_name=base_ctx.series_name,
            series_display=base_ctx.series_display,
            version=base_ctx.version,
            profile_name=base_ctx.profile_name,
            build_number=base_ctx.build_number,
            components=base_ctx.components,
            network=base_ctx.network,
            usb=base_ctx.usb,
            packager=base_ctx.packager,
            profile=base_ctx.profile,
            secrets={"wifi": {"ssid": 'My "Home" Net', "password": '#pass"word\\$9'}, "security": {}, "device": {}},
        )
        with tempfile.TemporaryDirectory() as tmp:
            header = write_firmware_override_header(ctx, Path(tmp))
            text = header.read_text(encoding="utf-8")
            self.assertIn('#define OPTIFI_WIFI_SSID "My \\"Home\\" Net"', text)
            self.assertIn('#define OPTIFI_WIFI_PASSWORD "#pass\\"word\\\\$9"', text)
            self.assertIn("#define OPTIFI_USB_VID 0x303A", text)

    def test_oflog_reader_decodes_binary_records_and_summary(self) -> None:
        import struct

        with tempfile.TemporaryDirectory() as tmp:
            oflog_file = Path(tmp) / "test.oflog"
            with oflog_file.open("wb") as f:
                f.write(struct.pack(OFLOG_HEADER_FMT, OFLOG_MAGIC, 1, 16, 1700000000000))

                def write_rec(offset_ms: int, src: int, kind: int, payload: bytes) -> None:
                    f.write(struct.pack(OFLOG_RECORD_FMT, offset_ms, src, kind, len(payload)))
                    f.write(payload)

                write_rec(10, 1, 1, struct.pack(LOG_BIN_FMT, 50, 1, 2, 0, 700000, 1048576, 8388608))
                write_rec(
                    20,
                    1,
                    2,
                    struct.pack(WIFI_BIN_FMT, 1, -61, 0, bytes([192, 168, 88, 2]), 100, 200, b"OptiNet", b"\x00\x00\x00"),
                )
                write_rec(30, 1, 3, struct.pack(SYS_BIN_FMT, 150000, 340000, 8000000, 8388608, 790000, 1048576, 8388608))
                write_rec(40, 0, 4, struct.pack(HOST_STATS_FMT, 10, 20, 1000, 2000, 1, 2, 3, 4, 5, 0, 0, 0, 1))
                write_rec(45, 0, 5, struct.pack(LATENCY_SAMPLE_FMT, 1292, 120, 443, 55555, 1, 4))
                write_rec(50, 0, 5, struct.pack(LATENCY_SAMPLE_FMT, 100, 40, 53000, 53, 0, 6))
                # Trailing truncated partial header should be safely ignored
                f.write(b"\x01\x02\x03")

            summary, records_no_pkt = read_oflog(oflog_file, include_packets=False)
            self.assertEqual(summary.record_count, 6)
            self.assertEqual(summary.log_events, 1)
            self.assertEqual(summary.wifi_updates, 1)
            self.assertEqual(summary.sys_updates, 1)
            self.assertEqual(summary.host_stats_updates, 1)
            self.assertEqual(summary.latency_samples, 2)
            self.assertEqual(summary.min_latency_us, 40)
            self.assertEqual(summary.max_latency_us, 120)
            self.assertEqual(len(records_no_pkt), 4)
            self.assertIn("ESP32 booted", records_no_pkt[0]["text"])
            self.assertEqual(summary.latest_wifi["ip"], "192.168.88.2")
            self.assertEqual(summary.latest_esp_sys["flash_bytes"], 8388608)

            _, records_with_pkt = read_oflog(oflog_file, include_packets=True)
            self.assertEqual(len(records_with_pkt), 6)
            self.assertIn("TCP", records_with_pkt[4]["text"])
            self.assertIn("lat=120us", records_with_pkt[4]["text"])
            self.assertIn("DNS", records_with_pkt[5]["text"])

    def test_oflog_reader_extended_68b_sys_and_events(self) -> None:
        import struct

        packed_sys = struct.pack(
            SYS_BIN_EXT_FMT,
            142000, 340000, 118000, 81920, 96000,
            7950000, 8388608, 7900000,
            820000, 1572864, 8388608, 45123,
            240, 2100, 1950, 2400,
            270, 272, 9, 1,
            0, 6, 2, 0,
        )
        self.assertEqual(len(packed_sys), 68)

        with tempfile.TemporaryDirectory() as tmp:
            oflog_file = Path(tmp) / "ext.oflog"
            with oflog_file.open("wb") as f:
                f.write(struct.pack(OFLOG_HEADER_FMT, OFLOG_MAGIC, 1, 16, 1700000000000))

                def write_rec(offset_ms: int, src: int, kind: int, payload: bytes) -> None:
                    f.write(struct.pack(OFLOG_RECORD_FMT, offset_ms, src, kind, len(payload)))
                    f.write(payload)

                write_rec(10, 1, 1, struct.pack(LOG_BIN_FMT, 10, 10, 2, 2, 2, 11, 0))
                write_rec(20, 0, 1, struct.pack(LOG_BIN_FMT, 20, 107, 2, 2, 11, 1, 0))
                write_rec(30, 0, 1, struct.pack(LOG_BIN_FMT, 30, 108, 1, 2, 0, 0, 0))
                write_rec(40, 1, 3, packed_sys)

            summary, records = read_oflog(oflog_file, include_packets=False)
            self.assertEqual(summary.log_events, 3)
            self.assertEqual(summary.sys_updates, 1)
            self.assertIn("ESP32 Wi-Fi config updated | src=NVS ssid_len=11 err=0", records[0]["text"])
            self.assertIn("Host sent dynamic Wi-Fi config | ssid_len=11", records[1]["text"])
            self.assertIn("Host cleared saved NVS Wi-Fi", records[2]["text"])
            self.assertEqual(summary.latest_esp_sys["cpu_mhz"], 240)
            self.assertEqual(summary.latest_esp_sys["cred_source"], "NVS")
            self.assertEqual(summary.latest_esp_sys["pool_drops"], 1)
            text_summary = format_summary_text(summary)
            self.assertIn("ESP32 Health: CPU=240MHz CH=6 Mode=PERF Cred=NVS", text_summary)
            self.assertIn("Pool=270/272 Drops=1 NAT=9", text_summary)

        perf_ctx = load_forge_context(FORGE_ROOT, "velocity", "performance", target_os="linux")
        bal_ctx = load_forge_context(FORGE_ROOT, "velocity", "balanced", target_os="linux")
        self.assertIn("OPTIFI_DEFAULT_DIAG_TRACE=0", perf_ctx.profile.get("cmake_defs", []))
        self.assertIn("OPTIFI_DEFAULT_DIAG_TRACE=1", bal_ctx.profile.get("cmake_defs", []))

    def test_installer_rendering_and_cli_parser(self) -> None:
        cleanup = render_systemd_cleanup_script("optifi0", "/tmp/optifi.sock")
        self.assertIn('tuntap del dev "$ADAPTER" mode tap', cleanup)
        self.assertIn("/tmp/optifi_resolv.bak", cleanup)
        self.assertIn("/tmp/optifi_saved_routes.bak", cleanup)

        svc = render_systemd_service(Path("/opt/optifi"), "optifi-core-engine", Path("/var/log/optifi"))
        self.assertIn("ExecStartPre=-/opt/optifi/bin/optifi-cleanup.sh", svc)
        self.assertIn("ExecStart=/opt/optifi/bin/optifi-core-engine --oflog /var/log/optifi/session.oflog", svc)
        self.assertIn("ExecStopPost=-/opt/optifi/bin/optifi-cleanup.sh", svc)

        udev = render_udev_rule("303A", "4001", systemctl_bin="/usr/bin/systemctl")
        self.assertIn('ACTION=="add", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ENV{PRODUCT}=="303a/4001/*"', udev)
        self.assertIn('ENV{SYSTEMD_WANTS}="optifi-engine.service"', udev)
        self.assertIn('ACTION=="remove", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ENV{PRODUCT}=="303a/4001/*"', udev)
        self.assertIn("/usr/bin/systemctl --no-block stop optifi-engine.service", udev)

        launcher = render_ui_launcher(Path("/opt/optifi"), "optifi-app-rust")
        self.assertIn("exec /opt/optifi/bin/optifi-app-rust", launcher)
        desktop = render_desktop_entry(Path("/usr/local/bin/optifi"), "OptiFi Velocity")
        self.assertIn("Exec=/usr/local/bin/optifi", desktop)

        parser = build_parser()
        ins_args = parser.parse_args(["install", "--artifact", "dist/test.ofpkg", "--flash", "--port", "/dev/ttyUSB0"])
        self.assertEqual(ins_args.command, "install")
        self.assertTrue(ins_args.flash)
        self.assertEqual(ins_args.port, "/dev/ttyUSB0")
        self.assertIn("nmcli general reload dns-full", cleanup)

        build_args = parser.parse_args([
            "build", "--series", "velocity", "--standalone", "--no-encrypt",
            "--firmware-only", "--prebuilt-firmware-dir", "/tmp/fw"
        ])
        self.assertTrue(build_args.standalone)
        self.assertTrue(build_args.firmware_only)
        self.assertEqual(build_args.prebuilt_firmware_dir, "/tmp/fw")
        sa_args = parser.parse_args(["pack-standalone", "--artifact", "dist/test.ofpkg"])
        self.assertEqual(sa_args.command, "pack-standalone")
        un_args = parser.parse_args(["uninstall", "--purge-logs"])
        self.assertEqual(un_args.command, "uninstall")
        self.assertTrue(un_args.purge_logs)

    def test_standalone_linux_and_windows_packager_roundtrip(self) -> None:
        import json
        import subprocess
        import zipfile

        native_cmd = build_native_flash_command(
            Path("/tmp/optifi-flash"), Path("/tmp/fw.bin"), "/dev/ttyUSB0", baud=460800, no_reset=True
        )
        self.assertEqual(
            native_cmd,
            [
                str(Path("/tmp/optifi-flash")),
                "--bin",
                str(Path("/tmp/fw.bin")),
                "--port",
                "/dev/ttyUSB0",
                "--baud",
                "460800",
                "--no-reset",
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage_linux = root / "stage_linux"
            (stage_linux / "host").mkdir(parents=True)
            (stage_linux / "firmware").mkdir(parents=True)
            (stage_linux / "host" / "optifi-core-engine").write_bytes(b"ENG")
            (stage_linux / "host" / "optifi-app-rust").write_bytes(b"APP")
            (stage_linux / "host" / "optifi-flash").write_bytes(b"FLS")
            (stage_linux / "firmware" / "optifi.bin").write_bytes(b"FW")
            linux_manifest = {
                "artifact_id": "velocity-linux-0001-deadbee",
                "series": "velocity",
                "display_name": "OptiFi Velocity",
                "os": "linux",
                "usb": {"vid": "303A", "pid": "4001"},
                "network": {"linux_adapter": "optifi0", "linux_ipc_path": "/tmp/optifi.sock", "gateway_ip": "10.137.137.2"},
                "entry": {
                    "engine": "optifi-core-engine",
                    "flasher": "optifi-flash",
                    "app": "optifi-app-rust",
                    "firmware": "optifi.bin",
                    "baud": 921600,
                },
            }
            (stage_linux / "manifest.json").write_text(json.dumps(linux_manifest), encoding="utf-8")

            out_dir = root / "dist"
            out_files = package_standalone_bundle(stage_linux, linux_manifest, out_dir)
            self.assertEqual(len(out_files), 1)
            run_file = out_files[0]
            self.assertEqual(run_file.name, "velocity-linux-0001-deadbee.run")
            self.assertTrue(run_file.with_suffix(".run.sha256").exists())
            self.assertTrue(run_file.read_bytes().startswith(b"#!/bin/sh"))

            if os.name != "nt":
                help_res = subprocess.run([str(run_file), "--help"], capture_output=True, text=True, check=True)
                self.assertIn("Run and Play", help_res.stdout)
                inspect_res = subprocess.run([str(run_file), "--inspect"], capture_output=True, text=True, check=True)
                self.assertEqual(json.loads(inspect_res.stdout)["artifact_id"], "velocity-linux-0001-deadbee")

                ext_dir = root / "extracted"
                subprocess.run([str(run_file), "--extract-dir", str(ext_dir)], check=True)
                self.assertEqual((ext_dir / "host" / "optifi-flash").read_bytes(), b"FLS")
                self.assertTrue((ext_dir / "install" / "optifi-cleanup.sh").exists())
                self.assertTrue((ext_dir / "install" / "optifi-engine.service").exists())

            # Windows portable zip + batch + IExpress directive generation
            stage_win = root / "stage_win"
            (stage_win / "host").mkdir(parents=True)
            (stage_win / "firmware").mkdir(parents=True)
            (stage_win / "host" / "optifi-core-engine.exe").write_bytes(b"WENG")
            (stage_win / "host" / "optifi-app-rust.exe").write_bytes(b"WAPP")
            (stage_win / "host" / "optifi-flash.exe").write_bytes(b"WFLS")
            (stage_win / "host" / "wintun.dll").write_bytes(b"WTUN")
            (stage_win / "firmware" / "optifi.bin").write_bytes(b"WFW")
            win_manifest = {
                "artifact_id": "velocity-windows-0001-deadbee",
                "series": "velocity",
                "display_name": "OptiFi Velocity",
                "os": "windows",
                "entry": {
                    "engine": "optifi-core-engine.exe",
                    "flasher": "optifi-flash.exe",
                    "app": "optifi-app-rust.exe",
                    "firmware": "optifi.bin",
                    "baud": 921600,
                },
            }
            (stage_win / "manifest.json").write_text(json.dumps(win_manifest), encoding="utf-8")

            win_out = package_standalone_bundle(stage_win, win_manifest, out_dir)
            zip_file = win_out[0]
            self.assertEqual(zip_file.name, "velocity-windows-0001-deadbee-win64.zip")
            with zipfile.ZipFile(zip_file, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("velocity-windows-0001-deadbee/OptiFi-RunAndPlay.bat", names)
                self.assertIn("velocity-windows-0001-deadbee/OptiFi-Flash.bat", names)
                self.assertIn("velocity-windows-0001-deadbee/OptiFi-Cleanup.bat", names)
                self.assertIn("velocity-windows-0001-deadbee/iexpress_build.sed", names)
                self.assertIn("velocity-windows-0001-deadbee/host/optifi-flash.exe", names)
                self.assertIn("velocity-windows-0001-deadbee/host/wintun.dll", names)
                bat_bytes = zf.read("velocity-windows-0001-deadbee/OptiFi-RunAndPlay.bat")
                self.assertNotIn(b"\r\r\n", bat_bytes)
                sed_text = zf.read("velocity-windows-0001-deadbee/iexpress_build.sed").decode("ascii")
                self.assertIn("InsideCompressed=1", sed_text)
                self.assertIn('="optifi-flash.exe"', sed_text)
                self.assertNotIn('="host\\optifi-flash.exe"', sed_text)

                win_ctx = load_forge_context(FORGE_ROOT, "velocity", "balanced", target_os="windows", build_number=12)
                win_bundle = package_bundle(
                    ctx=win_ctx,
                    short_hash="win1234",
                    component_shas={"core_engine": "1", "app_rust": "2", "firmware_esp32s3": "3"},
                    results=[
                        BuildArtifactResult(
                            component_id="core_engine",
                            role="engine",
                            host_files=[stage_win / "host" / "optifi-core-engine.exe", stage_win / "host" / "optifi-flash.exe"],
                        ),
                        BuildArtifactResult(component_id="app_rust", role="app", host_files=[stage_win / "host" / "optifi-app-rust.exe"]),
                        BuildArtifactResult(component_id="firmware_esp32s3", role="firmware", firmware_merged_bin=stage_win / "firmware" / "optifi.bin"),
                    ],
                    fmt="ofpkg",
                    passphrase=None,
                )
                try:
                    ext_win = root / "ext_win_ofpkg"
                    verify_and_extract_bundle(win_bundle, ext_win, current_os="windows", passphrase=None)
                    flash_ps1 = (ext_win / "scripts" / "flash.ps1").read_text(encoding="utf-8")
                    launch_ps1 = (ext_win / "scripts" / "launch.ps1").read_text(encoding="utf-8")
                    self.assertIn("optifi-flash.exe", flash_ps1)
                    self.assertIn("--list-ports", flash_ps1)
                    self.assertIn("flash.log", flash_ps1)
                    self.assertIn("$LASTEXITCODE", flash_ps1)
                    self.assertIn("WindowsBuiltInRole]::Administrator", launch_ps1)
                    self.assertIn("--oflog", launch_ps1)
                    self.assertIn("HasExited", launch_ps1)
                finally:
                    if win_bundle.exists():
                        win_bundle.unlink()
                    sha_win = win_bundle.with_suffix(".ofpkg.sha256")
                    if sha_win.exists():
                        sha_win.unlink()
                    shutil.rmtree(FORGE_ROOT / ".cache" / "staging" / "velocity-windows-0012-win1234", ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
