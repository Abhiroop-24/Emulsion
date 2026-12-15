"""Diagnostic and before/after calibration workflow helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import numpy as np
from PIL import Image, ImageDraw

from retrocam.calibration.flatfield import (
    apply_flatfield,
    compute_grid_from_flatfield,
    measure_image_uniformity,
)
from retrocam.config.schema import CalibrationSettings


def render_before_after_comparison(
    raw_rgb: np.ndarray,
    cfg: CalibrationSettings,
    out_path: Path,
) -> dict[str, Any]:
    """Apply calibration and generate a side-by-side before/after comparison image."""
    corrected = apply_flatfield(raw_rgb, cfg)
    before_m = measure_image_uniformity(raw_rgb)
    after_m = measure_image_uniformity(corrected)

    h, w, _ = raw_rgb.shape
    panel_w, panel_h = 480, 360
    left = Image.fromarray(raw_rgb).resize((panel_w, panel_h), Image.Resampling.BILINEAR)
    right = Image.fromarray(corrected).resize((panel_w, panel_h), Image.Resampling.BILINEAR)

    canvas = Image.new("RGB", (panel_w * 2 + 24, panel_h + 64), (16, 16, 16))
    canvas.paste(left, (8, 8))
    canvas.paste(right, (panel_w + 16, 8))

    draw = ImageDraw.Draw(canvas)
    draw.text(
        (12, panel_h + 16),
        f"BEFORE  min_corner={before_m.min_corner_ratio:.2f}  BL={before_m.corner_luma_ratios['BL']:.2f} BR={before_m.corner_luma_ratios['BR']:.2f}",
        fill=(220, 220, 220),
    )
    draw.text(
        (panel_w + 20, panel_h + 16),
        f"AFTER   min_corner={after_m.min_corner_ratio:.2f}  BL={after_m.corner_luma_ratios['BL']:.2f} BR={after_m.corner_luma_ratios['BR']:.2f}",
        fill=(255, 255, 255),
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="PNG")
    return {
        "before_min_corner": before_m.min_corner_ratio,
        "after_min_corner": after_m.min_corner_ratio,
        "before_corners": before_m.corner_luma_ratios,
        "after_corners": after_m.corner_luma_ratios,
        "image_size": [w, h],
    }


def calibrate_from_flatfield_image(
    flat_img_path: Path,
    base_cfg: CalibrationSettings,
) -> dict[str, Any]:
    """Compute a 12x16 flat-field grid from a captured uniform white frame."""
    arr = np.asarray(Image.open(flat_img_path).convert("RGB"), dtype=np.uint8)
    grids = compute_grid_from_flatfield(
        arr,
        grid_shape=base_cfg.grid_shape,
        max_gain=base_cfg.max_gain,
    )
    return grids
