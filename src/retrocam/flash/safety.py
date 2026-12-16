"""Make sure the light goes off however the app ends.

Layers, from most to least graceful:
  1. App.stop() switches the flash off first thing (normal exit, UI shutdown).
  2. SIGTERM/SIGHUP (systemctl stop/restart): off at once, then the main
     loop is asked to stop. Without a handler Python dies on SIGTERM and no
     cleanup runs at all.
  3. Uncaught exception in any thread, and atexit: off.
  4. Hard death (SIGKILL, segfault in libcamera, watchdog kill): the service's
     ExecStopPost runs `python3 -m retrocam.flash off` in a new process.
  5. Hardware: a pull-down on the transistor gate/base keeps the light off
     whenever the pin is not driven (boot, crash, Pi unpowered).
And the controller forces the light off when it is created (app start).
"""

from __future__ import annotations

import atexit
import logging
import signal
import sys
import threading
from typing import Any, Callable

log = logging.getLogger("retrocam.flash")


def install_flash_safety(off: Callable[[], None], request_stop: Callable[[], None] | None = None) -> None:
    def safe_off() -> None:
        try:
            off()
        except Exception as exc:  # pragma: no cover - never raise from a safety hook
            log.error("Flash off failed: %s", exc)

    atexit.register(safe_off)

    prev_hook = sys.excepthook

    def excepthook(exc_type: Any, exc: Any, tb: Any) -> None:
        safe_off()
        prev_hook(exc_type, exc, tb)

    sys.excepthook = excepthook

    prev_thread_hook = threading.excepthook

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        safe_off()
        prev_thread_hook(args)

    threading.excepthook = thread_hook

    if threading.current_thread() is not threading.main_thread():
        return

    def on_signal(signum: int, _frame: Any) -> None:
        safe_off()
        log.info("Signal %d: flash off, stopping", signum)
        if request_stop is not None:
            request_stop()
        else:
            raise SystemExit(0)

    for name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, on_signal)
            except (OSError, ValueError):  # pragma: no cover
                pass
