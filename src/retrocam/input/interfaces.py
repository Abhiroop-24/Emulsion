"""Unified input abstraction for mouse, keyboard, and future GPIO/touch (M7)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol


InputKind = Literal["click", "right_click", "move", "wheel", "key", "quit"]


@dataclass(frozen=True)
class InputEvent:
    kind: InputKind
    timestamp_ns: int
    pos: tuple[int, int] | None = None
    delta: int = 0
    key: str = ""
    button: int = 0


class InputSource(Protocol):
    """Abstract input event source producing logical 640x480 coordinates and keys."""

    def poll(self) -> list[InputEvent]:
        ...
