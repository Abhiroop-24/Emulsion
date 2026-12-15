"""Deterministic fake input source for tests and headless demos."""

from __future__ import annotations

from collections import deque
from retrocam.input.interfaces import InputEvent


class FakeInputSource:
    """Queues synthetic InputEvents for tests and latency benchmarks."""

    def __init__(self, initial_events: list[InputEvent] | None = None) -> None:
        self._queue: deque[InputEvent] = deque(initial_events or [])

    def push(self, event: InputEvent) -> None:
        self._queue.append(event)

    def poll(self) -> list[InputEvent]:
        out: list[InputEvent] = []
        while self._queue:
            out.append(self._queue.popleft())
        return out
