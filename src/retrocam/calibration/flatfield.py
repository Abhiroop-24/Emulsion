"""Software flat-field, lens-shading, and hot-pixel calibration for OV5647 clone."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import numpy as np
from PIL import Image

from retrocam.config.schema import CalibrationSettings


@dataclass(frozen=True)
class UniformityMetrics:
    center_rgb: tuple[float, float, float]
    corner_luma_ratios: dict[str, float]
    corner_rg_ratios: dict[str, float]
    corner_bg_ratios: dict[str, float]
    min_corner_ratio: float
    corner_spread: float


def measure_image_uniformity(img_rgb: np.ndarray) -> UniformityMetrics:
    """Measure center vs corner luminance and R/G, B/G color balance."""
    h, w, _ = img_rgb.shape
    ch, cw = max(1, h // 8), max(1, w // 8)
    kh, kw = max(1, h // 6), max(1, w // 6)
    cy, cx = h // 2, w // 2
    regions = {
        "center": img_rgb[cy - ch : cy + ch, cx - cw : cx + cw],
        "TL": img_rgb[:kh, :kw],
        "TR": img_rgb[:kh, -kw:],
        "BL": img_rgb[-kh:, :kw],
        "BR": img_rgb[-kh:, -kw:],
    }
    means: dict[str, np.ndarray] = {}
    lumas: dict[str, float] = {}
    for name, reg in regions.items():
        m = reg.astype(np.float32).mean(axis=(0, 1))
        means[name] = m
        lumas[name] = float(0.299 * m[0] + 0.587 * m[1] + 0.114 * m[2])

    c_luma = max(lumas["center"], 1.0)
    corner_luma = {k: lumas[k] / c_luma for k in ("TL", "TR", "BL", "BR")}
    corner_rg = {
        k: float(means[k][0] / max(means[k][1], 1.0))
        for k in ("center", "TL", "TR", "BL", "BR")
    }
    corner_bg = {
        k: float(means[k][2] / max(means[k][1], 1.0))
        for k in ("center", "TL", "TR", "BL", "BR")
    }
    vals = list(corner_luma.values())
    return UniformityMetrics(
        center_rgb=(float(means["center"][0]), float(means["center"][1]), float(means["center"][2])),
        corner_luma_ratios=corner_luma,
        corner_rg_ratios=corner_rg,
        corner_bg_ratios=corner_bg,
        min_corner_ratio=min(vals),
        corner_spread=max(vals) - min(vals),
    )


def compute_grid_from_flatfield(
    img_rgb: np.ndarray,
    grid_shape: tuple[int, int] = (12, 16),
    max_gain: float = 1.45,
) -> dict[str, list[list[float]]]:
    """Derive a smooth 12x16 RGB gain grid from a uniform flat-field reference frame."""
    rows, cols = grid_shape
    h, w, _ = img_rgb.shape
    raw_means = np.zeros((rows, cols, 3), dtype=np.float32)
    for r in range(rows):
        y0 = (r * h) // rows
        y1 = ((r + 1) * h) // rows
        for c in range(cols):
            x0 = (c * w) // cols
            x1 = ((c + 1) * w) // cols
            raw_means[r, c] = img_rgb[y0:y1, x0:x1].mean(axis=(0, 1))

    # Normalize each channel to the central 2x2 blocks so overall exposure doesn't shift.
    r_mid0, r_mid1 = max(0, rows // 2 - 1), min(rows, rows // 2 + 1)
    c_mid0, c_mid1 = max(0, cols // 2 - 1), min(cols, cols // 2 + 1)
    center_ref = np.maximum(raw_means[r_mid0:r_mid1, c_mid0:c_mid1].mean(axis=(0, 1)), 1.0)

    gains = np.clip(center_ref[None, None, :] / np.maximum(raw_means, 1.0), 1.0, max_gain)
    # Mild 3x3 box smooth to prevent block artifacts or noise overfitting
    padded = np.pad(gains, ((1, 1), (1, 1), (0, 0)), mode="edge")
    smoothed = (
        padded[:-2, :-2] + padded[:-2, 1:-1] + padded[:-2, 2:]
        + padded[1:-1, :-2] + padded[1:-1, 1:-1] + padded[1:-1, 2:]
        + padded[2:, :-2] + padded[2:, 1:-1] + padded[2:, 2:]
    ) / 9.0
    smoothed = np.clip(smoothed, 1.0, max_gain)
    return {
        "grid_r": np.round(smoothed[..., 0], 4).tolist(),
        "grid_g": np.round(smoothed[..., 1], 4).tolist(),
        "grid_b": np.round(smoothed[..., 2], 4).tolist(),
    }


def build_gain_map_lowres(
    height: int,
    width: int,
    cfg: CalibrationSettings,
    map_size: tuple[int, int] = (160, 120),
) -> np.ndarray:
    """Build a compact float32 gain map at (map_h, map_w, 3) then bilinear-scale."""
    mw, mh = map_size
    yy = np.linspace(-1.0, 1.0, mh, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, mw, dtype=np.float32)[None, :]
    r2 = 0.5 * (xx * xx + yy * yy)  # corners -> r2 = 1.0
    r4 = r2 * r2

    gain_lr = np.ones((mh, mw, 3), dtype=np.float32)
    if cfg.mode in ("radial", "radial_plus_grid"):
        for idx, ch in enumerate(("r", "g", "b")):
            c2, c4 = cfg.radial_coeffs_rgb[ch]
            gain_lr[..., idx] += cfg.strength * (c2 * r2 + c4 * r4)

    if cfg.mode in ("grid", "radial_plus_grid") and cfg.grid_r and cfg.grid_g and cfg.grid_b:
        for idx, grid in enumerate((cfg.grid_r, cfg.grid_g, cfg.grid_b)):
            g_arr = np.asarray(grid, dtype=np.float32)
            # Upsample small grid (e.g. 12x16) smoothly to (mw, mh)
            g_norm = np.clip((g_arr - 1.0) / max(cfg.max_gain - 1.0, 1e-4), 0.0, 1.0)
            g_img = Image.fromarray((g_norm * 255.0).astype(np.uint8)).resize(
                (mw, mh), Image.Resampling.BILINEAR
            )
            g_up = 1.0 + (np.asarray(g_img, dtype=np.float32) / 255.0) * (cfg.max_gain - 1.0)
            if cfg.mode == "grid":
                gain_lr[..., idx] = 1.0 + cfg.strength * (g_up - 1.0)
            else:
                # Blend radial baseline with measured residual grid
                gain_lr[..., idx] = 0.5 * gain_lr[..., idx] + 0.5 * (1.0 + cfg.strength * (g_up - 1.0))

    return np.clip(gain_lr, 1.0, cfg.max_gain)


def suppress_hot_pixels(img_rgb: np.ndarray, threshold_ratio: float = 4.0) -> tuple[np.ndarray, int]:
    """Detect and replace isolated hot pixels using a fast 3x3 neighbor median check."""
    # Evaluate on luminance channel to keep memory small; only fix sparse outliers
    luma = (
        img_rgb[..., 0].astype(np.uint16) * 77
        + img_rgb[..., 1].astype(np.uint16) * 150
        + img_rgb[..., 2].astype(np.uint16) * 29
    ) >> 8
    # Fast 4-neighbor average on inner region
    nbr_avg = (
        luma[:-2, 1:-1] + luma[2:, 1:-1] + luma[1:-1, :-2] + luma[1:-1, 2:]
    ) >> 2
    inner = luma[1:-1, 1:-1]
    hot_mask = (inner > 180) & (inner > (nbr_avg * threshold_ratio).astype(np.uint16))
    count = int(np.count_nonzero(hot_mask))
    if count == 0:
        return img_rgb, 0
    out = img_rgb.copy()
    ys, xs = np.nonzero(hot_mask)
    ys += 1
    xs += 1
    out[ys, xs] = (
        (
            img_rgb[ys - 1, xs].astype(np.uint16)
            + img_rgb[ys + 1, xs].astype(np.uint16)
            + img_rgb[ys, xs - 1].astype(np.uint16)
            + img_rgb[ys, xs + 1].astype(np.uint16)
        )
        >> 2
    ).astype(np.uint8)
    return out, count


_GAIN_CACHE: dict[tuple[Any, ...], np.ndarray] = {}


def _get_cached_gain_delta_u8(h: int, w: int, cfg: CalibrationSettings) -> np.ndarray:
    key = (
        h,
        w,
        cfg.mode,
        round(cfg.strength, 4),
        round(cfg.max_gain, 4),
        tuple(sorted((k, v) for k, v in cfg.radial_coeffs_rgb.items())),
        cfg.grid_r is not None,
    )
    cached = _GAIN_CACHE.get(key)
    if cached is not None:
        return cached
    gain_lr = build_gain_map_lowres(h, w, cfg)
    q_lr = np.clip((gain_lr - 1.0) * 256.0 + 0.5, 0, 255).astype(np.uint8)
    gain_delta_full = np.asarray(
        Image.fromarray(q_lr).resize((w, h), Image.Resampling.BILINEAR),
        dtype=np.uint8,
    )
    if len(_GAIN_CACHE) >= 2:
        _GAIN_CACHE.clear()
    _GAIN_CACHE[key] = gain_delta_full
    return gain_delta_full


def apply_flatfield(img_rgb: np.ndarray, cfg: CalibrationSettings) -> np.ndarray:
    """Apply memory-bounded flat-field gain correction + optional hot-pixel repair."""
    if not cfg.enabled or cfg.mode == "off" or cfg.strength <= 0.0:
        return img_rgb

    work = img_rgb
    if cfg.hot_pixel_mitigation:
        work, _ = suppress_hot_pixels(work, cfg.hot_pixel_threshold_ratio)

    h, w, _ = work.shape

    # Quantize gain in Q8 fixed-point [256 .. 511] (covers up to 1.996x) for fast uint16 strip multiply
    # Clamp max_gain in fixed-point path via float fallback only if max_gain >= 1.99
    if cfg.max_gain < 1.99:
        gain_delta_full = _get_cached_gain_delta_u8(h, w, cfg)
        out = np.empty_like(work)
        strip = 81
        for y0 in range(0, h, strip):
            y1 = min(h, y0 + strip)
            # In-place uint32 arithmetic in 81-row strips (~2.5 MB scratch vs 75 MB)
            w_s = work[y0:y1].astype(np.uint32)
            g_s = gain_delta_full[y0:y1].astype(np.uint32)
            g_s += np.uint32(256)
            np.multiply(w_s, g_s, out=w_s)
            del g_s
            w_s += np.uint32(128)
            w_s >>= np.uint32(8)
            np.clip(w_s, 0, 255, out=w_s)
            out[y0:y1] = w_s.astype(np.uint8)
        return out

    gain_lr = build_gain_map_lowres(h, w, cfg)
    max_delta = max(cfg.max_gain - 1.0, 1e-4)
    q_lr = np.clip(((gain_lr - 1.0) / max_delta) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    gain_full_u8 = np.asarray(
        Image.fromarray(q_lr).resize((w, h), Image.Resampling.BILINEAR),
        dtype=np.uint8,
    )

    out = np.empty_like(work)
    strip = 81
    scale_step = np.float32(max_delta / 255.0)
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        g_strip = gain_full_u8[y0:y1].astype(np.float32)
        g_strip *= scale_step
        g_strip += np.float32(1.0)
        res = work[y0:y1].astype(np.float32)
        res *= g_strip
        del g_strip
        res += np.float32(0.5)
        np.clip(res, 0.0, 255.0, out=res)
        out[y0:y1] = res.astype(np.uint8)
    return out
