"""Minimal pure-stdlib systemd sd_notify / watchdog helper."""

from __future__ import annotations

import os
import socket


def sd_notify(state: str) -> bool:
    """Send a notification datagram to systemd NOTIFY_SOCKET if running under systemd."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(addr)
            sock.sendall(state.encode("utf-8"))
        return True
    except OSError:
        return False
