"""Fast live-view luminance histogram computation."""

from __future__ import annotations

import numpy as np


def compute_luma_histogram(frame_rgb: np.ndarray, bins: int = 64) -> np.ndarray:
    """Compute normalized 64-bin luminance histogram on subsampled preview (<1ms)."""
    sub = frame_rgb[::4, ::4]
    # Fast integer BT.601 luma approximation
    luma = (
        sub[..., 0].astype(np.uint16) * 77
        + sub[..., 1].astype(np.uint16) * 150
        + sub[..., 2].astype(np.uint16) * 29
    ) >> 8
    shift = max(0, 8 - int(np.log2(bins)))
    counts = np.bincount((luma >> shift).ravel(), minlength=bins)[:bins]
    peak = max(1, int(counts.max()))
    return counts.astype(np.float32) / float(peak)
