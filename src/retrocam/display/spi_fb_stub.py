"""SPI TFT RGB565 framebuffer backend stub (/dev/fbN, 320x240) for M7."""

from __future__ import annotations

import logging
from pathlib import Path
import numpy as np
import pygame

log = logging.getLogger("retrocam.display.spi_fb")


def surface_to_rgb565_bytes(surface: pygame.Surface, target_size: tuple[int, int] = (320, 240)) -> bytes:
    """Downscale logical 640x480 Surface to target_size and pack little-endian RGB565 bytes."""
    work = surface
    if surface.get_size() != target_size:
        work = pygame.transform.smoothscale(surface, target_size)
    # pygame.surfarray.array3d returns shape (W, H, 3); transpose to (H, W, 3) row-major
    rgb = np.transpose(pygame.surfarray.array3d(work), (1, 0, 2))
    r = (rgb[..., 0].astype(np.uint16) & 0xF8) << 8
    g = (rgb[..., 1].astype(np.uint16) & 0xFC) << 3
    b = rgb[..., 2].astype(np.uint16) >> 3
    rgb565 = (r | g | b).astype("<u2")
    return rgb565.tobytes()


class SpiFramebufferStub:
    """Stub backend converting 640x480 UI canvas into 320x240 RGB565 framebuffer writes."""

    def __init__(
        self,
        fb_path: Path = Path("/dev/fb1"),
        logical_size: tuple[int, int] = (640, 480),
        panel_size: tuple[int, int] = (320, 240),
    ) -> None:
        self.logical_size = logical_size
        self.panel_size = panel_size
        self.fb_path = fb_path
        self.is_headless = True
        self._fh = None
        self.frames_written = 0

    def start(self) -> None:
        # Stub: if /dev/fbN doesn't exist yet, fall back safely to null sink while validating conversion
        if self.fb_path.exists():
            self._fh = self.fb_path.open("r+b", buffering=0)
            log.info("SPI FB stub opened %s (%dx%d RGB565)", self.fb_path, *self.panel_size)
        else:
            log.info("SPI FB stub active (device %s absent; dry-run pack mode)", self.fb_path)

    def present(self, canvas: pygame.Surface) -> None:
        payload = surface_to_rgb565_bytes(canvas, self.panel_size)
        if self._fh is not None:
            self._fh.seek(0)
            self._fh.write(payload)
        self.frames_written += 1

    def stop(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None
