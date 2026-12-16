"""Still-image cleaning stage: runs on the ISP output before any Look.

Order (each step only touches what it needs to):

1. Area downscale to the output size (averages sensor noise away).
2. Chroma-only denoise: Cb/Cr are median-filtered and blurred at half size,
   which removes colour speckle and blotches without softening detail.
3. Light luma denoise: a thresholded blur, so flat walls smooth out while
   edges (large differences) are left alone.
4. Luma-only unsharp mask with a threshold, so noise is not sharpened.
5. Highlight roll-off: compensates the capture EV bias with a soft shoulder,
   so bright walls keep their tone instead of clipping to white.

Pure numpy + Pillow (C filters) so it stays fast on a Pi 3B+.
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageFilter

from retrocam.config.schema import CleanSettings

__all__ = ["CleanSettings", "clean_still", "downscale_area", "output_size", "rolloff_lut"]


_ROLLOFF_CACHE: dict[tuple[float, float], list[int]] = {}


def output_size(src_w: int, src_h: int, target_mp: float) -> tuple[int, int]:
    """Largest size <= target_mp megapixels with the source aspect, rounded to even pixels."""
    if target_mp <= 0 or src_w * src_h <= target_mp * 1_000_000:
        return src_w, src_h
    scale = math.sqrt(target_mp * 1_000_000 / (src_w * src_h))
    w = max(2, int(src_w * scale) // 2 * 2)
    h = max(2, int(src_h * scale) // 2 * 2)
    return w, h


def rolloff_lut(ev_comp: float, knee: float) -> list[int]:
    """8-bit LUT: undo `ev_comp` stops of underexposure in linear light, then a smooth shoulder.

    Below the knee the curve is the plain exposure gain; above it highlights
    approach white asymptotically instead of clipping.
    """
    key = (round(ev_comp, 3), round(knee, 3))
    cached = _ROLLOFF_CACHE.get(key)
    if cached is not None:
        return cached
    gain = 2.0 ** ev_comp
    k_lin = _srgb_to_lin(knee)
    lut: list[int] = []
    for i in range(256):
        lin = _srgb_to_lin(i / 255.0) * gain
        if lin > k_lin:
            # Exponential shoulder: slope 1 at the knee, asymptote at 1.0
            room = 1.0 - k_lin
            lin = k_lin + room * (1.0 - math.exp(-(lin - k_lin) / room))
        lut.append(max(0, min(255, int(round(_lin_to_srgb(lin) * 255.0)))))
    _ROLLOFF_CACHE[key] = lut
    return lut


def _srgb_to_lin(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _lin_to_srgb(v: float) -> float:
    v = max(0.0, min(1.0, v))
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _denoise_chroma(ch: Image.Image, s: CleanSettings) -> Image.Image:
    w, h = ch.size
    small = ch.resize((max(1, w // 2), max(1, h // 2)), Image.Resampling.BOX)
    if s.chroma_median >= 3:
        small = small.filter(ImageFilter.MedianFilter(s.chroma_median | 1))
    if s.chroma_blur > 0.05:
        small = small.filter(ImageFilter.GaussianBlur(s.chroma_blur))
    return small.resize((w, h), Image.Resampling.BICUBIC)


def _denoise_luma(y: Image.Image, s: CleanSettings) -> Image.Image:
    if s.luma_denoise <= 0.01:
        return y
    yy = np.asarray(y, dtype=np.int16)
    blur = np.asarray(y.filter(ImageFilter.GaussianBlur(s.luma_denoise_radius)), dtype=np.int16)
    d = blur - yy
    t = max(1, int(s.luma_denoise_threshold))
    # Weight 1 for |d| <= t, falling linearly to 0 at 2t (edges keep their contrast)
    wgt = np.clip(2 * t - np.abs(d), 0, t).astype(np.int32)
    amt = int(round(256 * min(1.0, s.luma_denoise)))
    out = yy + ((d.astype(np.int32) * wgt * amt) // (t * 256)).astype(np.int16)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="L")


def downscale_area(img: Image.Image, target_mp: float) -> Image.Image:
    """Area-filter (box) downscale to at most `target_mp` megapixels; never upscales."""
    tw, th = output_size(img.size[0], img.size[1], target_mp)
    if (tw, th) == img.size:
        return img
    return img.resize((tw, th), Image.Resampling.BOX)


def clean_still(img: Image.Image, s: CleanSettings, *, ev_comp: float | None = None) -> Image.Image:
    """Denoise, sharpen and roll off highlights (steps 2-5; call downscale_area first).

    `ev_comp` is how many stops to give back in the midtones; by default it
    undoes `s.ev_bias`. Pass 0 when the capture was not biased (manual exposure).
    """
    if not s.enabled:
        return img
    y, cb, cr = img.convert("YCbCr").split()
    cb = _denoise_chroma(cb, s)
    cr = _denoise_chroma(cr, s)
    y = _denoise_luma(y, s)
    if s.sharpen_percent > 0:
        y = y.filter(
            ImageFilter.UnsharpMask(
                radius=s.sharpen_radius, percent=s.sharpen_percent, threshold=s.sharpen_threshold
            )
        )
    out = Image.merge("YCbCr", (y, cb, cr)).convert("RGB")
    comp = -s.ev_bias if ev_comp is None else float(ev_comp)
    if abs(comp) > 1e-3 or s.rolloff_knee < 0.999:
        out = out.point(rolloff_lut(comp, s.rolloff_knee) * 3)
    return out
