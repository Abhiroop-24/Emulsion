"""Digital zoom state helper."""

from __future__ import annotations

from retrocam.camera.controls import compute_scaler_crop
from retrocam.camera.interfaces import ControlBounds


ZOOM_STEPS: tuple[float, ...] = (1.0, 2.0, 4.0)


def next_zoom(current: float) -> float:
    for idx, val in enumerate(ZOOM_STEPS):
        if abs(current - val) < 0.01:
            return ZOOM_STEPS[(idx + 1) % len(ZOOM_STEPS)]
    return ZOOM_STEPS[0]


def zoom_crop_rect(zoom: float, bounds: ControlBounds | None) -> tuple[int, int, int, int]:
    return compute_scaler_crop(zoom, bounds)
