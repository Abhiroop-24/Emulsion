"""Power, safe shutdown, RTC hook, and dev escape hatch checks."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess

log = logging.getLogger("retrocam.system.power")


def is_nocam_flagged(flag_path: Path) -> bool:
    """Return True if dev escape flag file exists (stops autostart into camera)."""
    return flag_path.exists()


def has_hardware_rtc() -> bool:
    """Future DS3231 hook: returns True when /dev/rtc0 is bound."""
    return Path("/dev/rtc0").exists()


def sync_from_rtc_if_present() -> bool:
    """Future DS3231 hook: read hardware RTC into system clock when available."""
    if not has_hardware_rtc():
        return False
    try:
        res = subprocess.run(["sudo", "-n", "hwclock", "-s"], capture_output=True, text=True, timeout=3.0)
        return res.returncode == 0
    except Exception as exc:
        log.warning("hwclock -s failed: %s", exc)
        return False


def execute_safe_shutdown(dry_run: bool = False, reboot: bool = False) -> tuple[bool, str]:
    """Flush filesystems, then power off (or restart) the Pi cleanly."""
    try:
        os.sync()
    except Exception:
        pass
    verb = "reboot" if reboot else "poweroff"
    if dry_run:
        return True, f"{'Restart' if reboot else 'Shutdown'} dry-run OK"
    log.info("Safe %s requested from the UI", verb)
    try:
        res = subprocess.run(
            ["sudo", "-n", "systemctl", verb],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        if res.returncode == 0:
            return True, "Restarting..." if reboot else "Shutting down..."
        return False, res.stderr.strip() or f"{verb} refused"
    except Exception as exc:
        return False, str(exc)
