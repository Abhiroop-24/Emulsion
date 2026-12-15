"""System health monitor: CPU temp, vcgencmd throttled flags, disk, Wi-Fi, NTP clock."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

log = logging.getLogger("retrocam.system.monitor")


@dataclass(frozen=True)
class SystemStats:
    cpu_temp_c: float | None = None
    throttled_raw: int = 0
    undervoltage_now: bool = False
    throttled_now: bool = False
    undervoltage_occurred: bool = False
    throttled_occurred: bool = False
    disk_free_mb: int = 0
    disk_total_mb: int = 0
    disk_low: bool = False
    disk_critical: bool = False
    wifi_connected: bool = False
    wifi_ssid: str = ""
    wifi_rssi_dbm: int | None = None
    clock_synced: bool = False
    has_rtc: bool = False


def parse_throttled_flags(raw_hex_or_int: str | int) -> tuple[int, bool, bool, bool, bool]:
    if isinstance(raw_hex_or_int, str):
        txt = raw_hex_or_int.strip().split("=")[-1]
        val = int(txt, 16) if txt.startswith("0x") else int(txt)
    else:
        val = int(raw_hex_or_int)
    uv_now = bool(val & (1 << 0))
    throt_now = bool(val & (1 << 2))
    uv_hist = bool(val & (1 << 16))
    throt_hist = bool(val & (1 << 18))
    return val, uv_now, throt_now, uv_hist, throt_hist


def check_clock_synced() -> bool:
    """Determine if system clock is trustworthy (NTP synced, hardware RTC, or year >= 2026)."""
    if Path("/run/systemd/timesync/synchronized").exists():
        return True
    if Path("/dev/rtc0").exists():
        return True
    try:
        out = subprocess.check_output(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            text=True,
            timeout=1.0,
        ).strip()
        if out.lower() == "yes":
            return True
    except Exception:
        pass
    return datetime.now().year >= 2026


def sample_system_stats(dcim_dir: Path, low_mb: int = 500, critical_mb: int = 100) -> SystemStats:
    temp_c: float | None = None
    thermal = Path("/sys/class/thermal/thermal_zone0/temp")
    if thermal.exists():
        try:
            temp_c = int(thermal.read_text(encoding="utf-8").strip()) / 1000.0
        except Exception:
            pass

    throt_raw, uv_now, throt_now, uv_hist, throt_hist = 0, False, False, False, False
    try:
        out = subprocess.check_output(["vcgencmd", "get_throttled"], text=True, timeout=1.0).strip()
        throt_raw, uv_now, throt_now, uv_hist, throt_hist = parse_throttled_flags(out)
    except Exception:
        pass

    free_mb, total_mb = 0, 0
    try:
        target = dcim_dir if dcim_dir.exists() else dcim_dir.parent
        usage = shutil.disk_usage(target)
        free_mb = int(usage.free // (1024 * 1024))
        total_mb = int(usage.total // (1024 * 1024))
    except Exception:
        pass

    wifi_ok = False
    ssid = ""
    rssi: int | None = None
    try:
        r = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=1.0)
        if r.returncode == 0 and r.stdout.strip():
            wifi_ok = True
            ssid = r.stdout.strip()
    except Exception:
        pass
    wireless = Path("/proc/net/wireless")
    if wireless.exists():
        try:
            for line in wireless.read_text(encoding="utf-8").splitlines()[2:]:
                parts = line.split()
                if len(parts) >= 4:
                    rssi = int(float(parts[3].rstrip(".")))
                    wifi_ok = True
                    break
        except Exception:
            pass

    return SystemStats(
        cpu_temp_c=temp_c,
        throttled_raw=throt_raw,
        undervoltage_now=uv_now,
        throttled_now=throt_now,
        undervoltage_occurred=uv_hist,
        throttled_occurred=throt_hist,
        disk_free_mb=free_mb,
        disk_total_mb=total_mb,
        disk_low=0 < free_mb < low_mb,
        disk_critical=0 < free_mb < critical_mb,
        wifi_connected=wifi_ok,
        wifi_ssid=ssid,
        wifi_rssi_dbm=rssi,
        clock_synced=check_clock_synced(),
        has_rtc=Path("/dev/rtc0").exists(),
    )


class SystemMonitor:
    """Periodic background hardware & connectivity monitor."""

    def __init__(self, dcim_dir: Path, interval_sec: float = 2.0) -> None:
        self._dcim_dir = dcim_dir
        self._interval = interval_sec
        self._stats = sample_system_stats(dcim_dir)
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._throttle_logged = False

    def start(self) -> None:
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run, name="system-monitor", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop_ev.is_set():
            stats = sample_system_stats(self._dcim_dir)
            with self._lock:
                self._stats = stats
            if (stats.undervoltage_now or stats.throttled_now) and not self._throttle_logged:
                log.warning(
                    "Power/thermal warning: throttled=0x%x temp=%sC",
                    stats.throttled_raw,
                    stats.cpu_temp_c,
                )
                self._throttle_logged = True
            self._stop_ev.wait(self._interval)

    def get_stats(self) -> SystemStats:
        with self._lock:
            return self._stats

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
