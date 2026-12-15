"""SDL2/Pygame display backend using GPU-scaled 640x480 4:3 canvas."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import pygame

log = logging.getLogger("retrocam.display.sdl")


def configure_sdl_environment(prefer_kms: bool = False) -> str:
    """Ensure SDL2 environment variables target active Wayland or KMSDRM session."""
    if os.environ.get("SDL_VIDEODRIVER"):
        return os.environ["SDL_VIDEODRIVER"]

    uid = os.getuid()
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}"))
    wayland_sock = runtime_dir / os.environ.get("WAYLAND_DISPLAY", "wayland-0")

    if not prefer_kms and wayland_sock.exists():
        os.environ.setdefault("XDG_RUNTIME_DIR", str(runtime_dir))
        os.environ.setdefault("WAYLAND_DISPLAY", wayland_sock.name)
        os.environ["SDL_VIDEODRIVER"] = "wayland"
        return "wayland"

    if os.environ.get("DISPLAY"):
        os.environ["SDL_VIDEODRIVER"] = "x11"
        return "x11"

    os.environ["SDL_VIDEODRIVER"] = "kmsdrm"
    return "kmsdrm"


class SdlDisplayBackend:
    """Presents a 640x480 logical 4:3 canvas via SDL2 SCALED GPU scaling."""

    def __init__(
        self,
        logical_size: tuple[int, int] = (640, 480),
        fullscreen: bool = True,
        hide_cursor: bool = False,
        title: str = "RetroCam",
        prefer_kms: bool = False,
    ) -> None:
        self.logical_size = logical_size
        self.fullscreen = fullscreen
        self.hide_cursor = hide_cursor
        self.title = title
        self.prefer_kms = prefer_kms
        self.is_headless = False
        self._screen: pygame.Surface | None = None
        self.driver_name: str = ""

    def start(self) -> None:
        chosen = configure_sdl_environment(prefer_kms=self.prefer_kms)
        try:
            pygame.display.init()
            pygame.font.init()
            self._open_window()
        except pygame.error as exc:
            # Fallback if kmsdrm fails because a compositor already owns DRM
            if chosen == "kmsdrm":
                log.warning("SDL kmsdrm failed (%s); retrying wayland", exc)
                pygame.quit()
                os.environ["SDL_VIDEODRIVER"] = "wayland"
                pygame.display.init()
                pygame.font.init()
                self._open_window()
            else:
                raise

        self.driver_name = pygame.display.get_driver()
        pygame.mouse.set_visible(not self.hide_cursor)
        info = pygame.display.Info()
        log.info(
            "SDL display ready: driver=%s logical=%s physical=%dx%d fullscreen=%s",
            self.driver_name,
            self.logical_size,
            info.current_w,
            info.current_h,
            self.fullscreen,
        )

    def _open_window(self) -> None:
        flags = pygame.SCALED
        if self.fullscreen:
            flags |= pygame.FULLSCREEN
        self._screen = pygame.display.set_mode(self.logical_size, flags)
        pygame.display.set_caption(self.title)

    def create_canvas(self) -> pygame.Surface:
        return pygame.Surface(self.logical_size)

    def present(self, canvas: pygame.Surface) -> None:
        if self._screen is None:
            raise RuntimeError("SdlDisplayBackend not started")
        if canvas.get_size() != self.logical_size:
            scaled = pygame.transform.smoothscale(canvas, self.logical_size)
            self._screen.blit(scaled, (0, 0))
        else:
            self._screen.blit(canvas, (0, 0))
        pygame.display.flip()

    def stop(self) -> None:
        if pygame.get_init():
            pygame.quit()
        self._screen = None
