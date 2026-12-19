"""Affine touch calibration: raw ADS7846 coordinates -> screen pixels.

    screen_x = a*raw_x + b*raw_y + c
    screen_y = d*raw_x + e*raw_y + f

An affine map absorbs scale, offset, swapped axes (b/d dominate instead of a/e) and
inverted axes (negative coefficients), so the panel's rotation needs no special cases.
"""

from __future__ import annotations

import numpy as np

Matrix = tuple[float, float, float, float, float, float]

# 4 corners (inset so the finger can hit them) + centre, for a 480x320 screen
def calibration_targets(w: int, h: int, inset: int = 28) -> list[tuple[int, int]]:
    return [(inset, inset), (w - inset, inset), (w - inset, h - inset), (inset, h - inset), (w // 2, h // 2)]


def verification_targets(w: int, h: int) -> list[tuple[int, int]]:
    """Points not used for the fit, to measure the real error."""
    return [(w // 4, h // 4), (3 * w // 4, h // 4), (3 * w // 4, 3 * h // 4), (w // 4, 3 * h // 4)]


def fit_affine(raw: list[tuple[float, float]], screen: list[tuple[float, float]]) -> Matrix:
    """Least-squares affine fit (needs >= 3 non-collinear points; 5 over-determine it)."""
    if len(raw) != len(screen) or len(raw) < 3:
        raise ValueError("need at least 3 point pairs")
    a = np.array([[x, y, 1.0] for x, y in raw], dtype=np.float64)
    sx = np.array([p[0] for p in screen], dtype=np.float64)
    sy = np.array([p[1] for p in screen], dtype=np.float64)
    cx, *_ = np.linalg.lstsq(a, sx, rcond=None)
    cy, *_ = np.linalg.lstsq(a, sy, rcond=None)
    return (float(cx[0]), float(cx[1]), float(cx[2]), float(cy[0]), float(cy[1]), float(cy[2]))


def apply_affine(m: Matrix, x: float, y: float) -> tuple[float, float]:
    return (m[0] * x + m[1] * y + m[2], m[3] * x + m[4] * y + m[5])


def errors_px(m: Matrix, raw: list[tuple[float, float]], screen: list[tuple[float, float]]) -> list[float]:
    out = []
    for (rx, ry), (tx, ty) in zip(raw, screen):
        px, py = apply_affine(m, rx, ry)
        out.append(float(np.hypot(px - tx, py - ty)))
    return out
