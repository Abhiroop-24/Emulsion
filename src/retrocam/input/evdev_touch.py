"""Resistive touch (ADS7846 on the Waveshare 3.5" LCD) read directly with python-evdev.

No X, no libinput calibration: raw ABS_X/ABS_Y go through our affine matrix
(``spi.touch_matrix`` in config/app.yaml, made by tools/touch_calibrate.py).

Events: a touch-down emits ``move`` (so the button under the finger shows its pressed
state at once) and ``click`` (the action fires on press, like a camera button);
dragging emits ``move``; lifting emits ``move`` with ``pos=None`` (pressed state off).
"""

from __future__ import annotations

import logging
import time
from statistics import median

from retrocam.input.interfaces import InputEvent
from retrocam.input.touch_calibration import Matrix, apply_affine

log = logging.getLogger("retrocam.input.touch")

TOUCH_NAME = "ADS7846 Touchscreen"


def open_touch_device(device: str = "auto"):
    """The evdev InputDevice for the panel's touch controller, or None."""
    import evdev  # python3-evdev; imported here so non-Pi machines never need it

    if device and device != "auto":
        return evdev.InputDevice(device)
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        if dev.name == TOUCH_NAME:
            return dev
        dev.close()
    return None


class RawTouchReader:
    """Non-blocking reader of raw (x, y, down) samples from an ADS7846 evdev device."""

    def __init__(self, dev) -> None:
        from evdev import ecodes

        self.dev = dev
        self._ec = ecodes
        self.x: int | None = None
        self.y: int | None = None
        self.down = False

    def read_frames(self) -> list[tuple[int | None, int | None, bool]]:
        """One (x, y, down) per SYN_REPORT since the last call."""
        ec = self._ec
        frames: list[tuple[int | None, int | None, bool]] = []
        try:
            for e in self.dev.read():
                if e.type == ec.EV_ABS:
                    if e.code == ec.ABS_X:
                        self.x = e.value
                    elif e.code == ec.ABS_Y:
                        self.y = e.value
                elif e.type == ec.EV_KEY and e.code == ec.BTN_TOUCH:
                    self.down = bool(e.value)
                elif e.type == ec.EV_SYN and e.code == ec.SYN_REPORT:
                    frames.append((self.x, self.y, self.down))
        except BlockingIOError:
            pass
        return frames


class EvdevTouchSource:
    """InputSource mapping ADS7846 touches to logical canvas coordinates."""

    def __init__(
        self,
        matrix: Matrix,
        logical_size: tuple[int, int] = (480, 320),
        device: str = "auto",
        settle_samples: int = 1,
    ) -> None:
        self.matrix = matrix
        self.logical_size = logical_size
        self.device = device
        self.settle_samples = settle_samples  # resistive panels: first sample after press is the noisiest
        self._reader: RawTouchReader | None = None
        self._was_down = False
        self._pending_down: list[tuple[int, int]] = []
        self.available = False

    def start(self) -> None:
        try:
            dev = open_touch_device(self.device)
        except Exception as exc:  # noqa: BLE001 - no touch must not stop the camera
            log.warning("Touch unavailable: %s", exc)
            return
        if dev is None:
            log.warning("Touch unavailable: no '%s' input device", TOUCH_NAME)
            return
        try:
            dev.grab()  # in 'both' mode keep cage/libinput from turning it into a second pointer
        except OSError as exc:
            log.debug("Touch grab failed: %s", exc)
        self._reader = RawTouchReader(dev)
        self.available = True
        log.info("Touch ready: %s (%s) matrix=%s", dev.path, dev.name, [round(v, 5) for v in self.matrix])

    def stop(self) -> None:
        if self._reader is not None:
            try:
                self._reader.dev.ungrab()
            except OSError:
                pass
            self._reader.dev.close()
            self._reader = None

    def to_screen(self, rx: float, ry: float) -> tuple[int, int]:
        x, y = apply_affine(self.matrix, rx, ry)
        w, h = self.logical_size
        return (max(0, min(w - 1, int(round(x)))), max(0, min(h - 1, int(round(y)))))

    def poll(self) -> list[InputEvent]:
        if self._reader is None:
            return []
        out: list[InputEvent] = []
        now = time.monotonic_ns()
        for rx, ry, down in self._reader.read_frames():
            if down and rx is not None and ry is not None:
                pos = self.to_screen(rx, ry)
                if not self._was_down:
                    # collect a sample or two before deciding where the press landed
                    self._pending_down.append(pos)
                    if len(self._pending_down) > self.settle_samples:
                        px = int(median(p[0] for p in self._pending_down[1:]))
                        py = int(median(p[1] for p in self._pending_down[1:]))
                        out.append(InputEvent(kind="move", timestamp_ns=now, pos=(px, py)))
                        out.append(InputEvent(kind="click", timestamp_ns=now, pos=(px, py), button=1))
                        self._was_down = True
                        self._pending_down.clear()
                else:
                    out.append(InputEvent(kind="move", timestamp_ns=now, pos=pos))
            elif not down:
                if self._pending_down and not self._was_down:
                    # a very short tap ended before settling: still a tap
                    px, py = self._pending_down[-1]
                    out.append(InputEvent(kind="move", timestamp_ns=now, pos=(px, py)))
                    out.append(InputEvent(kind="click", timestamp_ns=now, pos=(px, py), button=1))
                self._pending_down.clear()
                if self._was_down or out:
                    out.append(InputEvent(kind="move", timestamp_ns=now, pos=None))
                self._was_down = False
        return out


class CompositeInputSource:
    """Merges several input sources (SDL mouse/keyboard on HDMI + SPI touch)."""

    def __init__(self, *sources) -> None:
        self.sources = [s for s in sources if s is not None]

    def poll(self) -> list[InputEvent]:
        out: list[InputEvent] = []
        for s in self.sources:
            out.extend(s.poll())
        return out
