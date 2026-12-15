"""SDL2/Pygame input adapter translating mouse, wheel, and keyboard events."""

from __future__ import annotations

import time
import pygame

from retrocam.input.interfaces import InputEvent


_KEY_NAMES = {
    pygame.K_SPACE: "space",
    pygame.K_RETURN: "enter",
    pygame.K_ESCAPE: "escape",
    pygame.K_m: "m",
    pygame.K_f: "f",
    pygame.K_g: "g",
    pygame.K_s: "s",
    pygame.K_z: "z",
    pygame.K_l: "l",
    pygame.K_q: "q",
    pygame.K_LEFT: "left",
    pygame.K_RIGHT: "right",
    pygame.K_UP: "up",
    pygame.K_DOWN: "down",
    pygame.K_BACKSPACE: "backspace",
    pygame.K_DELETE: "delete",
}


class SdlInputSource:
    """Polls Pygame/SDL2 events (already scaled to logical 640x480 by SDL SCALED)."""

    def __init__(self, logical_size: tuple[int, int] = (640, 480)) -> None:
        self.logical_size = logical_size

    def _clamp_pos(self, pos: tuple[int, int]) -> tuple[int, int]:
        w, h = self.logical_size
        return (max(0, min(w - 1, pos[0])), max(0, min(h - 1, pos[1])))

    def poll(self) -> list[InputEvent]:
        events: list[InputEvent] = []
        now_ns = time.monotonic_ns()
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                events.append(InputEvent(kind="quit", timestamp_ns=now_ns))
            elif ev.type == pygame.MOUSEBUTTONDOWN:
                pos = self._clamp_pos(ev.pos)
                if ev.button == 1:
                    events.append(InputEvent(kind="click", timestamp_ns=now_ns, pos=pos, button=1))
                elif ev.button == 3:
                    events.append(InputEvent(kind="right_click", timestamp_ns=now_ns, pos=pos, button=3))
                elif ev.button == 4:
                    events.append(InputEvent(kind="wheel", timestamp_ns=now_ns, pos=pos, delta=1))
                elif ev.button == 5:
                    events.append(InputEvent(kind="wheel", timestamp_ns=now_ns, pos=pos, delta=-1))
            elif ev.type == pygame.MOUSEWHEEL:
                pos = self._clamp_pos(pygame.mouse.get_pos())
                events.append(InputEvent(kind="wheel", timestamp_ns=now_ns, pos=pos, delta=int(ev.y)))
            elif ev.type == pygame.MOUSEMOTION:
                events.append(InputEvent(kind="move", timestamp_ns=now_ns, pos=self._clamp_pos(ev.pos)))
            elif ev.type == pygame.KEYDOWN:
                key_name = _KEY_NAMES.get(ev.key, pygame.key.name(ev.key))
                events.append(InputEvent(kind="key", timestamp_ns=now_ns, key=key_name))
        return events
