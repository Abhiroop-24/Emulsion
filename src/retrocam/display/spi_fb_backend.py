"""SPI TFT backend: draws the 480x320 UI straight into an fbtft framebuffer (/dev/fbN).

No X, no fbcp. The canvas is converted to the framebuffer's pixel format with one SDL
blit (RGB565 on the ILI9486), then written with pwrite(). Only the band of rows that
changed since the last frame is written, and fbtft sends just those lines over SPI, so
menus and static screens cost almost no SPI bandwidth. pwrite() never waits for the SPI
transfer (writing through mmap does: each page fault waits for fbtft's deferred-IO flush,
measured 68 ms per frame at 16 MHz), so the UI loop is not throttled by the panel.

Rotation belongs in the overlay (``dtoverlay=waveshare35a,rotate=...`` sets the panel's
MADCTL, free). ``sw_rotate=180`` flips the image in software as a fallback.
"""

from __future__ import annotations

import logging
import os
import struct
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pygame

try:
    import fcntl
except ImportError:  # Windows dev machines: the backend only runs on the Pi
    fcntl = None  # type: ignore[assignment]

log = logging.getLogger("retrocam.display.spi_fb")

_FBIOGET_VSCREENINFO = 0x4600
_KDSETMODE = 0x4B3A
_KD_TEXT, _KD_GRAPHICS = 0x00, 0x01


@dataclass(frozen=True)
class FbInfo:
    path: Path
    name: str
    width: int
    height: int
    bpp: int
    stride: int
    red: tuple[int, int]    # (offset, length)
    green: tuple[int, int]
    blue: tuple[int, int]

    @property
    def masks(self) -> tuple[int, int, int, int]:
        def m(off_len: tuple[int, int]) -> int:
            off, ln = off_len
            return ((1 << ln) - 1) << off
        return (m(self.red), m(self.green), m(self.blue), 0)


def find_spi_framebuffer(prefer: str = "auto") -> Path | None:
    """The fbtft framebuffer (name starts with 'fb_'), or the configured device path."""
    if prefer and prefer != "auto":
        return Path(prefer)
    root = Path("/sys/class/graphics")
    for d in sorted(root.glob("fb[0-9]*")):
        try:
            name = (d / "name").read_text().strip()
        except OSError:
            continue
        if name.startswith("fb_"):  # fbtft drivers: fb_ili9486, fb_ili9341, ...
            return Path("/dev") / d.name
    return None


def read_fb_info(path: Path) -> FbInfo:
    sysfs = Path("/sys/class/graphics") / path.name
    name = (sysfs / "name").read_text().strip()
    stride = int((sysfs / "stride").read_text())
    with open(path, "rb") as fh:
        buf = fcntl.ioctl(fh.fileno(), _FBIOGET_VSCREENINFO, bytes(160))
    xres, yres, _xv, _yv, _xo, _yo, bpp, _gray = struct.unpack_from("8I", buf, 0)
    r_off, r_len, _ = struct.unpack_from("3I", buf, 32)
    g_off, g_len, _ = struct.unpack_from("3I", buf, 44)
    b_off, b_len, _ = struct.unpack_from("3I", buf, 56)
    return FbInfo(path, name, xres, yres, bpp, stride, (r_off, r_len), (g_off, g_len), (b_off, b_len))


class SpiFramebufferBackend:
    """Presents a 480x320 canvas on an fbtft SPI panel, writing only the changed rows."""

    def __init__(
        self,
        logical_size: tuple[int, int] = (480, 320),
        fb_device: str = "auto",
        sw_rotate: int = 0,
        own_display: bool = True,
        set_tty_graphics: bool = True,
    ) -> None:
        self.logical_size = logical_size
        self.fb_device = fb_device
        self.sw_rotate = sw_rotate % 360
        self.own_display = own_display  # False when an SDL window (HDMI) owns pygame.display
        self.set_tty_graphics = set_tty_graphics
        self.is_headless = own_display
        self.info: FbInfo | None = None
        self._fd: int | None = None
        self._conv: pygame.Surface | None = None  # 16-bit surface in the panel's format
        self._prev: np.ndarray | None = None
        self._tty_fd: int | None = None
        self._cv = threading.Condition()
        self._pending: np.ndarray | None = None
        self._stop_writer = False
        self._writer: threading.Thread | None = None
        # stats
        self.frames = 0
        self.writes = 0
        self.rows_written = 0
        self.write_ms_total = 0.0
        self.skipped_frames = 0
        self.dropped_frames = 0

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        if self.own_display:
            os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
            pygame.display.init()
            pygame.font.init()
            # a tiny dummy display so convert()/fonts work; nothing is shown through SDL
            pygame.display.set_mode(self.logical_size)
        path = find_spi_framebuffer(self.fb_device)
        if path is None or not path.exists():
            raise RuntimeError(f"No SPI framebuffer found (fb_device={self.fb_device!r}); is the overlay loaded?")
        info = read_fb_info(path)
        if info.bpp != 16:
            raise RuntimeError(f"{path}: {info.bpp} bpp not supported (expected 16)")
        panel = (info.width, info.height)
        expect = self.logical_size if self.sw_rotate in (0, 180) else self.logical_size[::-1]
        if panel != expect:
            raise RuntimeError(f"{path} is {panel[0]}x{panel[1]}, canvas {self.logical_size} rotate={self.sw_rotate}")
        self.info = info
        self._fd = os.open(path, os.O_RDWR)
        self._conv = pygame.Surface(self.logical_size, 0, 16, info.masks)
        self._prev = None
        self._stop_writer = False
        self._writer = threading.Thread(target=self._writer_loop, name="spi-fb-writer", daemon=True)
        self._writer.start()
        if self.set_tty_graphics:
            self._tty_graphics(True)
        log.info(
            "SPI display ready: %s (%s) %dx%d %dbpp stride=%d rgb=%s/%s/%s sw_rotate=%d",
            path, info.name, info.width, info.height, info.bpp, info.stride,
            info.red, info.green, info.blue, self.sw_rotate,
        )

    def stop(self) -> None:
        if self._writer is not None:
            with self._cv:
                self._stop_writer = True
                self._cv.notify()
            self._writer.join(timeout=2.0)
            self._writer = None
        self._tty_graphics(False)
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        if self.own_display and pygame.get_init():
            pygame.quit()

    def _tty_graphics(self, on: bool) -> None:
        """Stop the text console (fbcon) drawing its cursor/messages over our image."""
        try:
            if on:
                if self._tty_fd is None and sys.stdin is not None and os.isatty(0):
                    fcntl.ioctl(0, _KDSETMODE, _KD_GRAPHICS)
                    self._tty_fd = 0
            elif self._tty_fd is not None:
                fcntl.ioctl(self._tty_fd, _KDSETMODE, _KD_TEXT)
                self._tty_fd = None
        except OSError as exc:
            log.debug("KDSETMODE failed: %s", exc)

    # ------------------------------------------------------------------ frames

    def create_canvas(self) -> pygame.Surface:
        return pygame.Surface(self.logical_size)

    def to_panel_pixels(self, canvas: pygame.Surface) -> np.ndarray:
        """(H, W) uint16 array in the panel's pixel format and orientation."""
        assert self._conv is not None
        if canvas.get_size() != self.logical_size:
            canvas = pygame.transform.smoothscale(canvas, self.logical_size)
        self._conv.blit(canvas, (0, 0))  # SDL converts 32-bit -> RGB565 in C
        w, h = self.logical_size
        raw = self._conv.get_buffer().raw  # row-major bytes copy (pitch may be padded)
        img = np.frombuffer(raw, dtype=np.uint16).reshape(h, self._conv.get_pitch() // 2)[:, :w]
        if self.sw_rotate == 180:
            img = img[::-1, ::-1]
        elif self.sw_rotate == 90:
            img = np.rot90(img, 1)
        elif self.sw_rotate == 270:
            img = np.rot90(img, 3)
        return np.ascontiguousarray(img)

    def present(self, canvas: pygame.Surface) -> None:
        """Convert in the UI thread (~2 ms); the writer thread does the diff and the pwrite."""
        if self._fd is None or self.info is None:
            raise RuntimeError("SpiFramebufferBackend not started")
        img = self.to_panel_pixels(canvas)
        with self._cv:
            if self._pending is not None:
                self.dropped_frames += 1  # the writer was still busy: only the newest frame matters
            self._pending = img
            self._cv.notify()
        self.frames += 1

    def _writer_loop(self) -> None:
        while True:
            with self._cv:
                while self._pending is None and not self._stop_writer:
                    self._cv.wait()
                if self._stop_writer and self._pending is None:
                    return
                img, self._pending = self._pending, None
            try:
                self._write_changed(img)
            except OSError as exc:  # never kill the UI over a panel write
                log.warning("SPI framebuffer write failed: %s", exc)

    def _write_changed(self, img: np.ndarray) -> None:
        assert self._fd is not None and self.info is not None
        t0 = time.perf_counter()
        h, w = img.shape
        prev = self._prev
        if prev is None:
            lo, hi = 0, h
        else:
            changed = np.flatnonzero((img != prev).any(axis=1))
            if changed.size == 0:
                self.skipped_frames += 1
                return
            lo, hi = int(changed[0]), int(changed[-1]) + 1
        # one contiguous band: fbtft refreshes from the first to the last dirty line anyway
        stride = self.info.stride
        if stride == w * 2:
            os.pwrite(self._fd, img[lo:hi].tobytes(), lo * stride)
        else:
            for y in range(lo, hi):
                os.pwrite(self._fd, img[y].tobytes(), y * stride)
        self._prev = img
        self.rows_written += hi - lo
        self.writes += 1
        self.write_ms_total += (time.perf_counter() - t0) * 1000.0

    def stats(self) -> dict[str, float]:
        n = max(1, self.writes)
        return {
            "frames": self.frames,
            "writes": self.writes,
            "unchanged": self.skipped_frames,
            "dropped": self.dropped_frames,
            "avg_rows": round(self.rows_written / n, 1),
            "avg_write_ms": round(self.write_ms_total / n, 2),
        }


class MirrorDisplayBackend:
    """display: both -> the SDL window (HDMI, for development) plus the SPI panel mirror."""

    def __init__(self, primary, mirror: SpiFramebufferBackend) -> None:
        self.primary = primary
        self.mirror = mirror
        self.logical_size = primary.logical_size
        self.is_headless = False

    def start(self) -> None:
        self.primary.start()
        try:
            self.mirror.start()
        except Exception as exc:  # noqa: BLE001 - the HDMI window must still work
            log.error("SPI mirror unavailable: %s", exc)
            self.mirror = None  # type: ignore[assignment]

    def create_canvas(self) -> pygame.Surface:
        return pygame.Surface(self.logical_size)

    def present(self, canvas: pygame.Surface) -> None:
        self.primary.present(canvas)
        if self.mirror is not None:
            self.mirror.present(canvas)

    def stop(self) -> None:
        if self.mirror is not None:
            self.mirror.stop()
        self.primary.stop()
