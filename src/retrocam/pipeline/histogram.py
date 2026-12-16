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


def compute_rgb_histogram(frame_rgb: np.ndarray, bins: int = 64) -> np.ndarray:
    """Per-channel histogram of the live preview: shape (3, bins), rows R, G, B.

    All three share one scale (the tallest bin of any channel = 1.0) so a colour cast shows as
    one channel sitting left or right of the others. Lightly smoothed so the curves don't jitter
    frame to frame. About 4 ms on a Pi 3B+ for a 640x480 preview (every 6th pixel).
    """
    sub = frame_rgb[::6, ::6, :3]  # ~8.5k pixels from a 640x480 preview: plenty for 64 bins
    shift = max(0, 8 - int(np.log2(bins)))
    # one bincount for all three channels: bin index + channel * bins
    idx = (sub >> shift).astype(np.int32) + np.array([0, bins, 2 * bins], dtype=np.int32)
    out = np.bincount(idx.ravel(), minlength=3 * bins)[: 3 * bins].reshape(3, bins).astype(np.float32)
    # 1-2-1 smoothing along the tonal axis
    padded = np.pad(out, ((0, 0), (1, 1)), mode="edge")
    out = (padded[:, :-2] + 2.0 * padded[:, 1:-1] + padded[:, 2:]) * 0.25
    peak = float(out.max())
    return out / peak if peak > 0 else out
