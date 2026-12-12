# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import json
import struct
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

OFLOG_MAGIC = b"OFLG"
OFLOG_HEADER_FMT = "<4sHHQ"
OFLOG_RECORD_FMT = "<IBBH"

LOG_BIN_FMT = "<IHBB3i"
WIFI_BIN_FMT = "<Bbh4sII33s3s"
SYS_BIN_FMT = "<7I"
SYS_BIN_EXT_FMT = "<12I8H4B"
HOST_STATS_FMT = "<12QB"
LATENCY_SAMPLE_FMT = "<IIHHBB"

OFLOG_HEADER_SIZE = struct.calcsize(OFLOG_HEADER_FMT)       # 16
OFLOG_RECORD_SIZE = struct.calcsize(OFLOG_RECORD_FMT)       # 8
LOG_BIN_SIZE = struct.calcsize(LOG_BIN_FMT)                 # 20
WIFI_BIN_SIZE = struct.calcsize(WIFI_BIN_FMT)               # 52
SYS_BIN_SIZE = struct.calcsize(SYS_BIN_FMT)                 # 28
SYS_BIN_EXT_SIZE = struct.calcsize(SYS_BIN_EXT_FMT)         # 68
HOST_STATS_SIZE = struct.calcsize(HOST_STATS_FMT)           # 97
LATENCY_SAMPLE_SIZE = struct.calcsize(LATENCY_SAMPLE_FMT)   # 14

SOURCE_NAMES = {0: "HOST", 1: "ESP32"}
LEVEL_NAMES = {0: "ERR", 1: "WARN", 2: "INFO", 3: "DEBUG"}
TAG_NAMES = {0: "CORE", 1: "USB", 2: "WIFI", 3: "BRIDGE", 4: "NET"}
PROTO_NAMES = {0: "OTHER", 1: "ARP", 2: "IPV4", 3: "ICMP", 4: "TCP", 5: "UDP", 6: "DNS", 7: "IPV6"}
POWER_MODE_NAMES = {0: "PERF", 1: "BAL", 2: "BATT"}
CRED_SRC_NAMES = {0: "NONE", 1: "BUILD", 2: "NVS", 3: "DYN"}


@dataclass
class OflogSummary:
    path: str
    version: int
    start_unix_ms: int
    record_count: int = 0
    log_events: int = 0
    wifi_updates: int = 0
    sys_updates: int = 0
    host_stats_updates: int = 0
    latency_samples: int = 0
    min_latency_us: int | None = None
    max_latency_us: int | None = None
    avg_latency_us: float | None = None
    p95_latency_us: int | None = None
    latest_wifi: dict[str, Any] | None = None
    latest_esp_sys: dict[str, Any] | None = None
    latest_host_stats: dict[str, Any] | None = None
    latest_wifi_list: list[str] | None = None


def _unpack_ip_le_i32(val: int) -> str:
    raw = struct.pack("<i", val)
    return ".".join(str(b) for b in raw)


def format_log_event(event_id: int, args: tuple[int, int, int]) -> str:
    a0, a1, a2 = args
    if event_id == 1:
        return f"ESP32 booted | app={a0}B part={a1}B flash={a2}B"
    if event_id == 2:
        return f"ESP32 stats | fw_rx={a0} fw_tx={a1} wifi={a2}"
    if event_id == 3:
        modes = {0: "PERFORMANCE", 1: "BALANCED", 2: "BATTERY"}
        return f"ESP32 power mode -> {modes.get(a0, str(a0))}"
    if event_id == 4:
        return "ESP32 Wi-Fi scan started"
    if event_id == 5:
        return f"ESP32 Wi-Fi connected ip={_unpack_ip_le_i32(a0)} rssi={a1}dBm"
    if event_id == 6:
        return f"ESP32 Wi-Fi disconnected reason={a0}"
    if event_id == 7:
        return f"ESP32 dropped invalid USB frame len={a0}"
    if event_id == 8:
        return f"ESP32 USB packet pool exhausted drops={a0}"
    if event_id == 9:
        return f"ESP32 LwIP oversize frame len={a0}"
    if event_id == 10:
        src = CRED_SRC_NAMES.get(a0, str(a0))
        return f"ESP32 Wi-Fi config updated | src={src} ssid_len={a1} err={a2}"
    if event_id == 100:
        return "Core engine initialized"
    if event_id == 101:
        return "Core engine stopped"
    if event_id == 102:
        return "USB device connected" if a0 <= 1 else "USB device reconnected"
    if event_id == 103:
        return "USB device disconnected"
    if event_id == 104:
        presets = {0: "PERFORMANCE", 1: "BATTERY", 2: "BALANCED"}
        return f"Host sent preset -> {presets.get(a0, str(a0))}"
    if event_id == 105:
        return "Host sent Wi-Fi scan request"
    if event_id == 106:
        return f"Host dropped oversize frame len={a0}"
    if event_id == 107:
        return f"Host sent dynamic Wi-Fi config | ssid_len={a0}"
    if event_id == 108:
        return "Host cleared saved NVS Wi-Fi"
    return f"event_id={event_id} args=({a0}, {a1}, {a2})"


def decode_record(offset_ms: int, source: int, kind: int, payload: bytes) -> dict[str, Any]:
    src_name = SOURCE_NAMES.get(source, f"SRC_{source}")
    base: dict[str, Any] = {"offset_ms": offset_ms, "source": src_name, "kind": kind}

    if kind == 1 and len(payload) == LOG_BIN_SIZE:
        ts_ms, event_id, level, tag_id, a0, a1, a2 = struct.unpack(LOG_BIN_FMT, payload)
        lvl = LEVEL_NAMES.get(level, f"L{level}")
        tag = TAG_NAMES.get(tag_id, f"T{tag_id}")
        msg = format_log_event(event_id, (a0, a1, a2))
        base.update({
            "kind_name": "LOG_EVENT",
            "esp_ts_ms": ts_ms,
            "event_id": event_id,
            "level": lvl,
            "tag": tag,
            "message": msg,
            "text": f"[+{offset_ms / 1000.0:8.3f}s] [{src_name}/{tag}] [{lvl}] {msg}",
        })
    elif kind == 2 and len(payload) == WIFI_BIN_SIZE:
        conn, rssi, reason, ip_raw, fw_rx, fw_tx, ssid_raw, _ = struct.unpack(WIFI_BIN_FMT, payload)
        ssid = ssid_raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        ip_str = ".".join(str(b) for b in ip_raw) if conn else "0.0.0.0"
        base.update({
            "kind_name": "WIFI_STATUS",
            "connected": bool(conn),
            "rssi": rssi,
            "last_reason": reason,
            "ip": ip_str,
            "fw_rx": fw_rx,
            "fw_tx": fw_tx,
            "ssid": ssid,
            "text": (
                f"[+{offset_ms / 1000.0:8.3f}s] [ESP32/WIFI] "
                f"conn={int(bool(conn))} ssid={ssid!r} ip={ip_str} rssi={rssi}dBm "
                f"reason={reason} rx={fw_rx} tx={fw_tx}"
            ),
        })
    elif kind == 3 and len(payload) == SYS_BIN_EXT_SIZE:
        (
            int_free, int_total, int_min_free, int_largest_blk, dma_free,
            psram_free, psram_total, psram_min_free,
            app_b, part_b, flash_b, uptime_ms,
            cpu_mhz, urx_hwm, utx_hwm, main_hwm,
            pool_free, pool_total, nat_active, pool_drops,
            power_mode, wifi_ch, cred_src, _reserved,
        ) = struct.unpack(SYS_BIN_EXT_FMT, payload)
        mode_str = POWER_MODE_NAMES.get(power_mode, f"M{power_mode}")
        cred_str = CRED_SRC_NAMES.get(cred_src, f"C{cred_src}")
        base.update({
            "kind_name": "SYS_STATS",
            "int_free": int_free,
            "int_total": int_total,
            "int_min_free": int_min_free,
            "int_largest_blk": int_largest_blk,
            "dma_free": dma_free,
            "psram_free": psram_free,
            "psram_total": psram_total,
            "psram_min_free": psram_min_free,
            "app_bytes": app_b,
            "part_bytes": part_b,
            "flash_bytes": flash_b,
            "uptime_ms": uptime_ms,
            "cpu_mhz": cpu_mhz,
            "urx_stack_hwm": urx_hwm,
            "utx_stack_hwm": utx_hwm,
            "main_stack_hwm": main_hwm,
            "usb_pool_free": pool_free,
            "usb_pool_total": pool_total,
            "nat_active": nat_active,
            "pool_drops": pool_drops,
            "power_mode": mode_str,
            "wifi_channel": wifi_ch,
            "cred_source": cred_str,
            "text": (
                f"[+{offset_ms / 1000.0:8.3f}s] [ESP32/SYS] "
                f"SRAM free={int_free // 1024}KB/{int_total // 1024}KB(min={int_min_free // 1024}KB) "
                f"PSRAM free={psram_free // 1024}KB/{psram_total // 1024}KB "
                f"Flash={app_b // 1024}KB/{part_b // 1024}KB({flash_b // (1024 * 1024)}MB) "
                f"CPU={cpu_mhz}MHz CH={wifi_ch} CRED={cred_str} MODE={mode_str} "
                f"POOL={pool_free}/{pool_total}(drop={pool_drops}) NAT={nat_active} "
                f"HWM=[urx:{urx_hwm} utx:{utx_hwm} main:{main_hwm}]"
            ),
        })
    elif kind == 3 and len(payload) == SYS_BIN_SIZE:
        int_free, int_total, psram_free, psram_total, app_b, part_b, flash_b = struct.unpack(SYS_BIN_FMT, payload)
        base.update({
            "kind_name": "SYS_STATS",
            "int_free": int_free,
            "int_total": int_total,
            "psram_free": psram_free,
            "psram_total": psram_total,
            "app_bytes": app_b,
            "part_bytes": part_b,
            "flash_bytes": flash_b,
            "text": (
                f"[+{offset_ms / 1000.0:8.3f}s] [ESP32/SYS] "
                f"SRAM free={int_free // 1024}KB/{int_total // 1024}KB "
                f"PSRAM free={psram_free // 1024}KB/{psram_total // 1024}KB "
                f"Flash app={app_b // 1024}KB/{part_b // 1024}KB (chip {flash_b // (1024 * 1024)}MB)"
            ),
        })
    elif kind == 4 and len(payload) == HOST_STATS_SIZE:
        vals = struct.unpack(HOST_STATS_FMT, payload)
        (tx_p, rx_p, tx_b, rx_b, arp, icmp, tcp, udp, dns, ipv6, other, dropped, usb_up) = vals
        base.update({
            "kind_name": "HOST_STATS",
            "tx_packets": tx_p,
            "rx_packets": rx_p,
            "tx_bytes": tx_b,
            "rx_bytes": rx_b,
            "arp": arp,
            "icmp": icmp,
            "tcp": tcp,
            "udp": udp,
            "dns": dns,
            "ipv6": ipv6,
            "other": other,
            "dropped": dropped,
            "usb_connected": bool(usb_up),
            "text": (
                f"[+{offset_ms / 1000.0:8.3f}s] [HOST/STATS] "
                f"TX={tx_p} ({tx_b}B) RX={rx_p} ({rx_b}B) "
                f"TCP={tcp} UDP={udp} DNS={dns} ICMP={icmp} ARP={arp} DROP={dropped} USB={int(bool(usb_up))}"
            ),
        })
    elif kind == 5 and len(payload) == LATENCY_SAMPLE_SIZE:
        nbytes, cost_us, src_p, dst_p, direction, proto = struct.unpack(LATENCY_SAMPLE_FMT, payload)
        dir_str = "TX" if direction == 0 else "RX"
        proto_str = PROTO_NAMES.get(proto, f"P{proto}")
        base.update({
            "kind_name": "LATENCY_SAMPLE",
            "bytes": nbytes,
            "cost_us": cost_us,
            "src_port": src_p,
            "dst_port": dst_p,
            "direction": dir_str,
            "proto": proto_str,
            "text": (
                f"[+{offset_ms / 1000.0:8.3f}s] [PKT] {dir_str} {proto_str} "
                f"{nbytes}B :{src_p}->:{dst_p} lat={cost_us}us"
            ),
        })
    elif kind == 6:
        csv = payload.decode("utf-8", errors="replace")
        ssids = [s for s in csv.split(",") if s]
        base.update({
            "kind_name": "WIFI_LIST",
            "ssids": ssids,
            "text": f"[+{offset_ms / 1000.0:8.3f}s] [ESP32/WIFI] SCAN_LIST={ssids}",
        })
    else:
        base.update({
            "kind_name": f"UNKNOWN_{kind}",
            "text": f"[+{offset_ms / 1000.0:8.3f}s] [{src_name}] kind={kind} len={len(payload)}",
        })
    return base


def read_header(f) -> tuple[int, int]:
    hdr = f.read(OFLOG_HEADER_SIZE)
    if len(hdr) < OFLOG_HEADER_SIZE:
        raise ValueError("File too small to be a valid .oflog container.")
    magic, version, hdr_size, start_unix_ms = struct.unpack(OFLOG_HEADER_FMT, hdr)
    if magic != OFLOG_MAGIC:
        raise ValueError(f"Invalid .oflog magic header: {magic!r}")
    if hdr_size > OFLOG_HEADER_SIZE:
        f.seek(hdr_size - OFLOG_HEADER_SIZE, 1)
    return version, start_unix_ms


def iter_oflog_records(path: Path) -> tuple[int, int, Iterator[dict[str, Any]]]:
    f = path.open("rb")
    try:
        version, start_unix_ms = read_header(f)
    except Exception:
        f.close()
        raise

    def _gen() -> Iterator[dict[str, Any]]:
        try:
            while True:
                rhdr = f.read(OFLOG_RECORD_SIZE)
                if len(rhdr) < OFLOG_RECORD_SIZE:
                    break
                offset_ms, source, kind, payload_len = struct.unpack(OFLOG_RECORD_FMT, rhdr)
                payload = f.read(payload_len) if payload_len > 0 else b""
                if len(payload) < payload_len:
                    break
                yield decode_record(offset_ms, source, kind, payload)
        finally:
            f.close()

    return version, start_unix_ms, _gen()


def read_oflog(path: Path, include_packets: bool = False) -> tuple[OflogSummary, list[dict[str, Any]]]:
    version, start_unix_ms, it = iter_oflog_records(path)
    summary = OflogSummary(path=str(path), version=version, start_unix_ms=start_unix_ms)
    records: list[dict[str, Any]] = []
    latencies: list[int] = []

    for rec in it:
        summary.record_count += 1
        kind = rec["kind"]
        if kind == 1:
            summary.log_events += 1
        elif kind == 2:
            summary.wifi_updates += 1
            summary.latest_wifi = rec
        elif kind == 3:
            summary.sys_updates += 1
            summary.latest_esp_sys = rec
        elif kind == 4:
            summary.host_stats_updates += 1
            summary.latest_host_stats = rec
        elif kind == 5:
            summary.latency_samples += 1
            latencies.append(int(rec["cost_us"]))
            if not include_packets:
                continue
        elif kind == 6:
            summary.latest_wifi_list = rec.get("ssids", [])
        records.append(rec)

    if latencies:
        latencies.sort()
        summary.min_latency_us = latencies[0]
        summary.max_latency_us = latencies[-1]
        summary.avg_latency_us = round(sum(latencies) / len(latencies), 2)
        p95_idx = min(len(latencies) - 1, int(len(latencies) * 0.95))
        summary.p95_latency_us = latencies[p95_idx]

    return summary, records


def follow_oflog(path: Path, include_packets: bool = False, poll_sec: float = 0.25) -> None:
    while not path.exists():
        time.sleep(poll_sec)

    with path.open("rb") as f:
        version, start_unix_ms = read_header(f)
        started_iso = datetime.fromtimestamp(start_unix_ms / 1000.0, tz=timezone.utc).isoformat()
        print(f"[OFLOG] Streaming v{version} started={started_iso} file={path}")
        while True:
            pos = f.tell()
            rhdr = f.read(OFLOG_RECORD_SIZE)
            if len(rhdr) < OFLOG_RECORD_SIZE:
                f.seek(pos)
                time.sleep(poll_sec)
                continue
            offset_ms, source, kind, payload_len = struct.unpack(OFLOG_RECORD_FMT, rhdr)
            payload = f.read(payload_len) if payload_len > 0 else b""
            if len(payload) < payload_len:
                f.seek(pos)
                time.sleep(poll_sec)
                continue
            if kind == 5 and not include_packets:
                continue
            rec = decode_record(offset_ms, source, kind, payload)
            print(rec["text"], flush=True)


def find_latest_oflog(logs_root: Path) -> Path | None:
    if not logs_root.exists():
        return None
    candidates = sorted(logs_root.glob("*/*.oflog"), key=lambda p: p.stat().st_mtime)
    return candidates[-1] if candidates else None


def format_summary_text(summary: OflogSummary) -> str:
    started_iso = datetime.fromtimestamp(summary.start_unix_ms / 1000.0, tz=timezone.utc).isoformat()
    lines = [
        f"File:         {summary.path}",
        f"Format:       OFLG v{summary.version} | Started: {started_iso}",
        (
            f"Records:      total={summary.record_count} (events={summary.log_events}, "
            f"wifi={summary.wifi_updates}, sys={summary.sys_updates}, "
            f"stats={summary.host_stats_updates}, pkts={summary.latency_samples})"
        ),
    ]
    if summary.latency_samples > 0:
        lines.append(
            f"Latency (us): min={summary.min_latency_us} avg={summary.avg_latency_us} "
            f"p95={summary.p95_latency_us} max={summary.max_latency_us}"
        )
    if summary.latest_wifi:
        w = summary.latest_wifi
        lines.append(
            f"Wi-Fi Uplink: conn={w['connected']} ssid={w['ssid']!r} ip={w['ip']} "
            f"rssi={w['rssi']}dBm reason={w['last_reason']} fw_rx={w['fw_rx']} fw_tx={w['fw_tx']}"
        )
    if summary.latest_esp_sys:
        s = summary.latest_esp_sys
        mem_line = (
            f"ESP32 Mem:    SRAM free={s['int_free']}B/{s['int_total']}B | "
            f"PSRAM free={s['psram_free']}B/{s['psram_total']}B | "
            f"App={s['app_bytes']}B/{s['part_bytes']}B (Flash {s['flash_bytes']}B)"
        )
        if "int_min_free" in s:
            mem_line += (
                f"\nESP32 Health: CPU={s['cpu_mhz']}MHz CH={s['wifi_channel']} "
                f"Mode={s['power_mode']} Cred={s['cred_source']} | "
                f"MinSRAM={s['int_min_free']}B MaxBlk={s['int_largest_blk']}B DMA={s['dma_free']}B | "
                f"Pool={s['usb_pool_free']}/{s['usb_pool_total']} Drops={s['pool_drops']} NAT={s['nat_active']} | "
                f"Stacks(urx={s['urx_stack_hwm']}B utx={s['utx_stack_hwm']}B main={s['main_stack_hwm']}B)"
            )
        lines.append(mem_line)
    if summary.latest_host_stats:
        h = summary.latest_host_stats
        lines.append(
            f"Bridge Totals: TX={h['tx_packets']} pkts ({h['tx_bytes']}B) | "
            f"RX={h['rx_packets']} pkts ({h['rx_bytes']}B) | Dropped={h['dropped']}"
        )
    return "\n".join(lines)


def to_json_payload(summary: OflogSummary, records: list[dict[str, Any]]) -> str:
    return json.dumps({"summary": asdict(summary), "records": records}, indent=2)
