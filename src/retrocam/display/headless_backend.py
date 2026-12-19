"""Headless PNG display backend for automated screenshots at 640x480 and 320x240."""

from __future__ import annotations

import os
from pathlib import Path
from PIL import Image
import pygame


class HeadlessDisplayBackend:
    """Offscreen display backend that captures PNG frames without a monitor."""

    def __init__(
        self,
        logical_size: tuple[int, int] = (640, 480),
        output_dir: Path | None = None,
    ) -> None:
        self.logical_size = logical_size
        self.output_dir = output_dir
        self.is_headless = True
        self.frame_count = 0
        self.last_surface: pygame.Surface | None = None

    def start(self) -> None:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        pygame.display.init()
        pygame.font.init()
        # Initialize tiny dummy display so pygame fonts and image conversions work
        pygame.display.set_mode(self.logical_size)

    def create_canvas(self) -> pygame.Surface:
        return pygame.Surface(self.logical_size)

    def present(self, canvas: pygame.Surface) -> None:
        self.last_surface = canvas.copy()
        self.frame_count += 1
        if self.output_dir is not None:
            self.save_pair(self.output_dir, f"frame_{self.frame_count:04d}")

    def save_pair(self, out_dir: Path, prefix: str) -> tuple[Path, ...]:
        if self.last_surface is None:
            raise RuntimeError("No frame presented yet")
        out_dir.mkdir(parents=True, exist_ok=True)
        raw = pygame.image.tostring(self.last_surface, "RGB")
        w, h = self.last_surface.get_size()
        if w * 3 != h * 4:  # e.g. the 480x320 SPI canvas: save it at its native size only
            p = out_dir / f"{prefix}_{w}x{h}.png"
            Image.frombytes("RGB", (w, h), raw).save(p, format="PNG")
            return (p,)
        img640 = Image.frombytes("RGB", self.last_surface.get_size(), raw)
        if img640.size != (640, 480):
            img640 = img640.resize((640, 480), Image.Resampling.BILINEAR)
        p640 = out_dir / f"{prefix}_640x480.png"
        img640.save(p640, format="PNG")

        img320 = img640.resize((320, 240), Image.Resampling.BILINEAR)
        p320 = out_dir / f"{prefix}_320x240.png"
        img320.save(p320, format="PNG")
        return p640, p320

    def stop(self) -> None:
        if pygame.get_init():
            pygame.quit()
