"""Still cleaning stage, grain and exposure-lock regressions (noise fix)."""

from __future__ import annotations

import numpy as np
from PIL import Image

from retrocam.camera.picamera2_backend import split_exposure
from retrocam.config.schema import CleanSettings
from retrocam.looks.artifacts import apply_seeded_grain
from retrocam.pipeline.clean import clean_still, downscale_area, output_size, rolloff_lut


def _noisy_flat(w: int = 400, h: int = 300, level=(200, 190, 170), sigma: float = 6.0) -> Image.Image:
    rng = np.random.default_rng(3)
    a = np.asarray(level, dtype=np.float32)[None, None, :] + rng.normal(0, sigma, (h, w, 3)).astype(np.float32)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def _chroma_std(img: Image.Image) -> float:
    _, cb, cr = img.convert("YCbCr").split()
    return float(np.std(np.asarray(cb, dtype=np.float32)) + np.std(np.asarray(cr, dtype=np.float32)))


def test_output_size_targets_two_megapixels_and_never_upscales() -> None:
    assert output_size(2592, 1944, 2.0) == (1632, 1224)
    assert output_size(640, 480, 2.0) == (640, 480)
    assert downscale_area(Image.new("RGB", (2592, 1944)), 2.0).size == (1632, 1224)


def test_clean_still_removes_chroma_noise_and_keeps_mean() -> None:
    src = _noisy_flat()
    out = clean_still(src, CleanSettings(ev_bias=0.0, rolloff_knee=1.0))
    assert out.size == src.size
    assert _chroma_std(out) < 0.35 * _chroma_std(src)
    assert np.allclose(np.asarray(out, dtype=np.float32).mean((0, 1)), np.asarray(src, dtype=np.float32).mean((0, 1)), atol=2.5)


def test_rolloff_never_clips_and_gives_back_ev_bias() -> None:
    lut = rolloff_lut(0.3, 0.8)
    assert lut[255] < 252  # white is compressed, not clipped
    assert all(b >= a for a, b in zip(lut, lut[1:]))  # monotonic
    assert lut[100] > 100  # midtones brightened by the compensation


def test_grain_is_mono_and_does_not_repeat() -> None:
    flat = Image.new("RGB", (1024, 512), (128, 128, 128))
    out = np.asarray(apply_seeded_grain(flat, 0.3, 1.0, False, np.random.default_rng(1)), dtype=np.int16)
    assert np.array_equal(out[..., 0], out[..., 1]) and np.array_equal(out[..., 1], out[..., 2])
    # The old grain repeated a 256 px tile; neighbouring tiles must now differ
    assert not np.array_equal(out[:256, :256], out[:256, 256:512])


def test_grain_strength_has_no_int16_overflow_on_bright_walls() -> None:
    # G*150 overflowed int16 above G=218, flipping the grain weight patch by patch
    rng_a, rng_b = np.random.default_rng(5), np.random.default_rng(5)
    lo = np.asarray(apply_seeded_grain(Image.new("RGB", (256, 256), (210, 214, 190)), 0.3, 1.0, True, rng_a), dtype=np.float32)
    hi = np.asarray(apply_seeded_grain(Image.new("RGB", (256, 256), (210, 222, 190)), 0.3, 1.0, True, rng_b), dtype=np.float32)
    assert abs(float(lo[..., 1].std()) - float(hi[..., 1].std())) < 0.25 * float(lo[..., 1].std())


def test_split_exposure_prefers_shutter_over_gain() -> None:
    assert split_exposure(20_000, 66_666) == (20_000, 1.0)
    exp, gain = split_exposure(133_000 * 0.81, 66_666)  # measured preview 1/30 s x4.0, -0.3 EV
    assert gain == 2.0 and 50_000 < exp <= 66_666
    exp, gain = split_exposure(4_000_000, 66_666)
    assert gain == 16.0 and exp * gain >= 3_999_000
