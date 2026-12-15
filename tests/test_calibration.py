from pathlib import Path
import numpy as np

from retrocam.calibration import (
    apply_flatfield,
    compute_grid_from_flatfield,
    measure_image_uniformity,
    suppress_hot_pixels,
)
from retrocam.config import load_config


REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_vignetted_frame(h: int = 240, w: int = 320) -> np.ndarray:
    yy = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r2 = 0.5 * (xx * xx + yy * yy)
    falloff = np.clip(1.0 - 0.35 * r2, 0.5, 1.0)
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[..., 0] = np.clip(200.0 * falloff * 0.94, 0, 255).astype(np.uint8)
    img[..., 1] = np.clip(200.0 * falloff, 0, 255).astype(np.uint8)
    img[..., 2] = np.clip(200.0 * falloff * 0.92, 0, 255).astype(np.uint8)
    return img


def test_flatfield_improves_corner_uniformity() -> None:
    cfg = load_config(REPO_ROOT / "config").calibration
    vignetted = _make_vignetted_frame()
    before = measure_image_uniformity(vignetted)
    corrected = apply_flatfield(vignetted, cfg)
    after = measure_image_uniformity(corrected)
    assert after.min_corner_ratio > before.min_corner_ratio


def test_compute_grid_from_flatfield_bounds() -> None:
    vignetted = _make_vignetted_frame(480, 640)
    grids = compute_grid_from_flatfield(vignetted, grid_shape=(12, 16), max_gain=1.45)
    for key in ("grid_r", "grid_g", "grid_b"):
        arr = np.asarray(grids[key], dtype=np.float32)
        assert arr.shape == (12, 16)
        assert arr.min() >= 1.0
        assert arr.max() <= 1.45


def test_hot_pixel_mitigation_repairs_isolated_spike() -> None:
    frame = np.full((64, 64, 3), 50, dtype=np.uint8)
    frame[20, 30] = (255, 255, 255)
    repaired, count = suppress_hot_pixels(frame, threshold_ratio=4.0)
    assert count == 1
    assert repaired[20, 30].tolist() == [50, 50, 50]


def test_flatfield_preserves_white_highlights_without_overflow() -> None:
    cfg = load_config(REPO_ROOT / "config").calibration
    white = np.full((120, 160, 3), 255, dtype=np.uint8)
    corrected = apply_flatfield(white, cfg)
    assert int(corrected.min()) == 255
    assert int(corrected.max()) == 255
