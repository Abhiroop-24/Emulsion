"""Flash light drivers behind one interface: direct GPIO LED, button-press, mock.

Every driver must be safe to call `off()` / `force_off()` from any thread, any
number of times. `force_off()` is used at start-up and by the crash hook, when
the in-memory state may be wrong.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import threading
import time
from typing import Callable, Protocol

from retrocam.config.schema import FlashButton, FlashGpioLed, FlashSettings

log = logging.getLogger("retrocam.flash")


class OutputLine(Protocol):
    def write(self, active: bool) -> None: ...
    def close(self) -> None: ...


class LgpioLine:
    """One GPIO output through lgpio (/dev/gpiochip0). Claimed in the inactive state."""

    def __init__(self, pin: int, active_high: bool = True, chip: int = 0) -> None:
        import lgpio  # type: ignore

        self._lg = lgpio
        self._pin = pin
        self._active_high = active_high
        self._h = lgpio.gpiochip_open(chip)
        try:
            lgpio.gpio_claim_output(self._h, pin, self._level(False))
        except Exception:
            lgpio.gpiochip_close(self._h)
            raise

    def _level(self, active: bool) -> int:
        return 1 if active == self._active_high else 0

    def write(self, active: bool) -> None:
        self._lg.gpio_write(self._h, self._pin, self._level(active))

    def close(self) -> None:
        # Drive inactive before releasing: on the Pi a released line keeps its last level
        try:
            self.write(False)
            self._lg.gpio_free(self._h, self._pin)
        finally:
            self._lg.gpiochip_close(self._h)


class FakeLine:
    """In-memory line for tests: records (monotonic_time, active) writes."""

    def __init__(self) -> None:
        self.active = False
        self.writes: list[tuple[float, bool]] = []
        self.closed = False

    def write(self, active: bool) -> None:
        self.active = active
        self.writes.append((time.monotonic(), active))

    def close(self) -> None:
        self.write(False)
        self.closed = True


class FlashDriver:
    name = "base"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._lit = False

    @property
    def is_lit(self) -> bool:
        return self._lit

    def on(self) -> None:
        raise NotImplementedError

    def off(self) -> None:
        raise NotImplementedError

    def force_off(self) -> None:
        self.off()

    def close(self) -> None:
        self.force_off()


class NoFlashDriver(FlashDriver):
    name = "none"

    def on(self) -> None:
        return

    def off(self) -> None:
        return


class MockFlashDriver(FlashDriver):
    """No hardware: logs what it would do and keeps an event list for tests and the UI."""

    name = "mock"

    def __init__(self) -> None:
        super().__init__()
        self.events: list[tuple[float, str]] = []

    def on(self) -> None:
        with self._lock:
            if not self._lit:
                self._lit = True
                self.events.append((time.monotonic(), "on"))
                log.info("[mock flash] ON")

    def off(self) -> None:
        with self._lock:
            if self._lit:
                self._lit = False
                self.events.append((time.monotonic(), "off"))
                log.info("[mock flash] OFF")

    def force_off(self) -> None:
        with self._lock:
            self._lit = False
            self.events.append((time.monotonic(), "force_off"))


class GpioLedDriver(FlashDriver):
    """LED (or LED driver board) switched by a transistor/MOSFET on one GPIO."""

    name = "gpio_led"

    def __init__(self, cfg: FlashGpioLed, line: OutputLine | None = None) -> None:
        super().__init__()
        self._line = line or LgpioLine(cfg.pin, cfg.active_high)
        self._line.write(False)

    def on(self) -> None:
        with self._lock:
            self._line.write(True)
            self._lit = True

    def off(self) -> None:
        with self._lock:
            self._line.write(False)
            self._lit = False

    def close(self) -> None:
        with self._lock:
            self._lit = False
            self._line.close()


class ButtonPressDriver(FlashDriver):
    """A torch whose own button is "pressed" by an optocoupler/transistor across its pad.

    The light's state cannot be read back, so it is tracked in a small state
    file: after a crash, the next start (or the systemd stop hook) knows the
    light was left on and performs the off action.
    """

    name = "button"

    def __init__(
        self,
        cfg: FlashButton,
        state_file: Path,
        line: OutputLine | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__()
        self._cfg = cfg
        self._state_file = state_file
        self._sleep = sleep
        self._line = line or LgpioLine(cfg.pin, cfg.active_high)
        self._line.write(False)  # never leave the "button" held
        self._lit = self._read_state()

    def _read_state(self) -> bool:
        try:
            return bool(json.loads(self._state_file.read_text()).get("lit", False))
        except (OSError, ValueError):
            return False

    def _write_state(self, lit: bool) -> None:
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps({"lit": lit, "t": time.time()}))
            tmp.replace(self._state_file)
        except OSError as exc:
            log.warning("Could not write flash state %s: %s", self._state_file, exc)

    def _press(self, hold_ms: int) -> None:
        self._line.write(True)
        try:
            self._sleep(hold_ms / 1000.0)
        finally:
            self._line.write(False)

    def _presses(self, n: int) -> None:
        for i in range(n):
            if i:
                self._sleep(self._cfg.gap_ms / 1000.0)
            self._press(self._cfg.press_ms)

    def on(self) -> None:
        with self._lock:
            if self._lit:
                return
            # Mark lit *before* pressing: a crash mid-sequence must still lead to an off action
            self._write_state(True)
            self._lit = True
            self._presses(self._cfg.on_presses)
            self._sleep(self._cfg.settle_ms / 1000.0)

    def off(self) -> None:
        with self._lock:
            if not self._lit:
                return
            if self._cfg.off_action == "hold":
                self._press(self._cfg.off_hold_ms)
            else:
                self._presses(self._cfg.off_presses)
            self._lit = False
            self._write_state(False)

    def force_off(self) -> None:
        with self._lock:
            self._line.write(False)
            self._lit = self._read_state() or self._lit
            self.off()

    def close(self) -> None:
        with self._lock:
            self.off()
            self._line.close()


def make_driver(cfg: FlashSettings, state_dir: Path) -> FlashDriver:
    """Build the configured driver; falls back to no flash if the hardware can't be opened."""
    try:
        if cfg.driver == "mock":
            return MockFlashDriver()
        if cfg.driver == "gpio_led":
            return GpioLedDriver(cfg.gpio_led)
        if cfg.driver == "button":
            return ButtonPressDriver(cfg.button, state_dir / "flash_state.json")
    except Exception as exc:
        log.error("Flash driver %s unavailable (%s); flash disabled", cfg.driver, exc)
    return NoFlashDriver()
