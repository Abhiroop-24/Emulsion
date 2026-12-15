"""Display backend abstractions."""

from __future__ import annotations

from typing import Protocol
import pygame


class DisplayBackend(Protocol):
    """Abstract 4:3 display target accepting a 640x480 logical RGB Surface."""

    logical_size: tuple[int, int]
    is_headless: bool

    def start(self) -> None:
        ...

    def present(self, canvas: pygame.Surface) -> None:
        ...

    def stop(self) -> None:
        ...
