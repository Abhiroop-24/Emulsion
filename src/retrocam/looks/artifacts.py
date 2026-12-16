"""Seeded, memory-bounded film & digicam artifact layers (81-row strip & low-res overlay)."""

from __future__ import annotations

import math
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

from retrocam.config.presets_schema import PresetDefinition


_VIGNETTE_CACHE: dict[tuple[int, int, int, int], np.ndarray] = {}


def monotone_curve(points: tuple[tuple[float, float], ...]) -> list[float]:
    """256-entry curve through `points` (Fritsch-Carlson monotone cubic: no overshoot)."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    n = len(xs)
    d = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(n - 1)]
    m = [d[0]] + [0.0 if d[i - 1] * d[i] <= 0 else (d[i - 1] + d[i]) / 2.0 for i in range(1, n - 1)] + [d[-1]]
    for i in range(n - 1):
        if d[i] == 0.0:
            m[i] = m[i + 1] = 0.0
        else:
            a, b = m[i] / d[i], m[i + 1] / d[i]
            h = a * a + b * b
            if h > 9.0:
                t = 3.0 / math.sqrt(h)
                m[i], m[i + 1] = t * a * d[i], t * b * d[i]
    out: list[float] = []
    for k in range(256):
        x = k / 255.0
        if x <= xs[0]:
            out.append(ys[0])
            continue
        if x >= xs[-1]:
            out.append(ys[-1])
            continue
        i = max(j for j in range(n - 1) if xs[j] <= x)
        hseg = xs[i + 1] - xs[i]
        t = (x - xs[i]) / hseg
        t2, t3 = t * t, t * t * t
        out.append(
            (2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * hseg * m[i]
            + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * hseg * m[i + 1]
        )
    return [max(0.0, min(1.0, v)) for v in out]


def apply_tone_and_color_curve(img: Image.Image, preset: PresetDefinition, strength: float) -> Image.Image:
    """Single-pass 1D per-channel curve combining black fade, S-curve contrast, highlight rolloff, temp & tint."""
    s = max(0.0, min(1.0, float(strength)))
    if s <= 0.0:
        return img

    fade = preset.tone.fade * s
    rolloff = preset.tone.highlight_rolloff * s
    contrast = preset.tone.contrast * s
    temp = preset.color.temperature * s
    sh_t = preset.color.shadow_tint
    hi_t = preset.color.highlight_tint

    curve_pts = preset.tone.curve
    need_curve = (
        bool(curve_pts)
        or abs(fade) > 1e-4
        or abs(rolloff) > 1e-4
        or abs(contrast) > 1e-4
        or abs(temp) > 1e-4
        or any(sh_t)
        or any(hi_t)
    )
    work = img
    if need_curve:
        # Temperature shifts R (+) and B (-) slightly
        ch_temp = (1.0 + 0.35 * temp, 1.0, 1.0 - 0.35 * temp)
        master = monotone_curve(curve_pts) if curve_pts else None
        lut: list[int] = []
        floor = fade * 255.0
        for ch_idx in range(3):
            sh_off = sh_t[ch_idx] * s
            hi_off = hi_t[ch_idx] * s
            tm = ch_temp[ch_idx]
            for i in range(256):
                x = i / 255.0
                if master is not None:
                    x = x + (master[i] - x) * s
                # Smooth S-curve via sinusoidal blend
                if abs(contrast) > 1e-4:
                    sc = x - contrast * 0.22 * math.sin(2.0 * math.pi * x)
                else:
                    sc = x
                # Highlight roll-off (positive compresses top shoulder; negative boosts highlight clip for digicam)
                if rolloff > 0.0 and sc > 0.65:
                    excess = (sc - 0.65) / 0.35
                    sc = 0.65 + 0.35 * (excess - rolloff * 0.28 * excess * excess)
                elif rolloff < 0.0 and sc > 0.55:
                    excess = (sc - 0.55) / 0.45
                    sc = 0.55 + 0.45 * (excess + (-rolloff) * 0.38 * (1.0 - excess) * excess)

                v = floor + max(0.0, min(1.0, sc)) * (255.0 - floor)
                # Shadow/highlight tint + temperature
                t = i / 255.0
                v = v * tm + sh_off * ((1.0 - t) ** 1.8) + hi_off * (t ** 1.8)
                lut.append(max(0, min(255, int(round(v)))))
        work = work.point(lut)

    sat = 1.0 + (preset.color.saturation - 1.0) * s
    if abs(sat - 1.0) > 0.01:
        work = ImageEnhance.Color(work).enhance(max(0.0, sat))
    return work


def apply_softness(img: Image.Image, radius_px: float) -> Image.Image:
    """Gentle optical softness up to 1.5 px."""
    r = max(0.0, min(1.5, float(radius_px)))
    if r <= 0.05:
        return img
    return img.filter(ImageFilter.GaussianBlur(radius=r))


def apply_chromatic_aberration(img: Image.Image, shift_px: float) -> Image.Image:
    """Subtle red/blue edge chromatic fringing (<=1.5 px), computed in 81-row strips."""
    amt = max(0.0, min(1.5, float(shift_px)))
    if amt <= 0.15:
        return img
    px = 1 if amt < 1.1 else 2
    out = np.array(img, dtype=np.uint8, copy=True)
    h, w, _ = out.shape
    if w < 16:
        return img
    # Edge mask: 0 in center, 1 at left/right margins (low-res 1D profile)
    xs = np.linspace(-1.0, 1.0, w, dtype=np.float32)
    edge_w = np.clip((xs * xs - 0.25) / 0.75, 0.0, 1.0)
    blend_alpha = (edge_w * min(1.0, amt * 0.75))[None, :]
    strip = 81
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        sub = out[y0:y1]
        r_src = sub[:, :, 0].astype(np.float32)
        b_src = sub[:, :, 2].astype(np.float32)
        r_shift = np.roll(r_src, px, axis=1)
        b_shift = np.roll(b_src, -px, axis=1)
        out[y0:y1, :, 0] = np.clip(r_src * (1.0 - blend_alpha) + r_shift * blend_alpha + 0.5, 0, 255).astype(np.uint8)
        out[y0:y1, :, 2] = np.clip(b_src * (1.0 - blend_alpha) + b_shift * blend_alpha + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(out)


def apply_vignette_and_flash(
    img: Image.Image,
    vignette: float = 0.0,
    flash_falloff: float = 0.0,
) -> Image.Image:
    """Combined radial lens vignette + optional on-camera flash center boost/falloff."""
    if vignette <= 0.01 and flash_falloff <= 0.01:
        return img
    w, h = img.size
    key = (w, h, int(round(vignette * 100)), int(round(flash_falloff * 100)))
    mask_u8 = _VIGNETTE_CACHE.get(key)
    if mask_u8 is None:
        mw, mh = 160, 120
        yy = np.linspace(-1.0, 1.0, mh, dtype=np.float32)[:, None]
        xx = np.linspace(-1.0, 1.0, mw, dtype=np.float32)[None, :]
        r2 = 0.5 * (xx * xx + yy * yy)
        gain_lr = np.ones((mh, mw), dtype=np.float32)
        if vignette > 0.01:
            gain_lr *= np.clip(1.0 - vignette * (0.45 * r2 + 0.55 * r2 * r2), 0.20, 1.0)
        if flash_falloff > 0.01:
            # Bright center flash cone falling steeply into dark surround
            flash_gain = 1.0 + flash_falloff * (0.28 * np.exp(-r2 * 2.4) - 0.42 * np.clip(r2, 0.0, 1.0))
            gain_lr *= np.clip(flash_gain, 0.30, 1.32)
        # Q7 fixed-point [0..255] where 128 = 1.0x gain (supports up to 1.99x center flash boost)
        q_lr = np.clip(gain_lr * 128.0 + 0.5, 0, 255).astype(np.uint8)
        mask_u8 = np.asarray(Image.fromarray(q_lr).resize((w, h), Image.Resampling.BILINEAR), dtype=np.uint8)
        if len(_VIGNETTE_CACHE) >= 6:
            _VIGNETTE_CACHE.clear()
        _VIGNETTE_CACHE[key] = mask_u8

    out = np.array(img, dtype=np.uint8, copy=True)
    strip = 81
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        sub = out[y0:y1].astype(np.uint32)
        sub *= mask_u8[y0:y1, :, None]
        sub += np.uint32(64)
        sub >>= np.uint32(7)
        np.clip(sub, 0, 255, out=sub)
        out[y0:y1] = sub.astype(np.uint8)
    return Image.fromarray(out)


def apply_bloom_and_halation(img: Image.Image, bloom: float = 0.0, halation: float = 0.0) -> Image.Image:
    """Low-res highlight halation (red-orange emulsion glow) + neutral highlight bloom."""
    if bloom <= 0.01 and halation <= 0.01:
        return img
    w, h = img.size
    sw, sh = max(32, w // 8), max(24, h // 8)
    small = img.resize((sw, sh), Image.Resampling.BILINEAR)
    work = img

    if bloom > 0.01:
        thresh = 224  # only real highlights glow; bright walls (~200-220) stay put
        sb = min(1.0, bloom)
        lut = [
            0 if i < thresh else int(((i - thresh) * 255 / max(1, 255 - thresh)) * sb)
            for i in range(256)
        ] * 3
        glow_s = small.point(lut).filter(ImageFilter.GaussianBlur(radius=5))
        glow = glow_s.resize((w, h), Image.Resampling.BILINEAR)
        work = ImageChops.screen(work, glow)

    if halation > 0.01:
        thresh_h = 228
        sh_amt = min(1.0, halation)
        lut_r = [0 if i < thresh_h else int(((i - thresh_h) * 255 / max(1, 255 - thresh_h)) * sh_amt * 0.95) for i in range(256)]
        lut_g = [0 if i < thresh_h else int(((i - thresh_h) * 255 / max(1, 255 - thresh_h)) * sh_amt * 0.28) for i in range(256)]
        lut_b = [0 if i < thresh_h else int(((i - thresh_h) * 255 / max(1, 255 - thresh_h)) * sh_amt * 0.08) for i in range(256)]
        halo_s = small.point(lut_r + lut_g + lut_b).filter(ImageFilter.GaussianBlur(radius=7))
        halo = halo_s.resize((w, h), Image.Resampling.BILINEAR)
        work = ImageChops.screen(work, halo)

    return work


def apply_seeded_chemistry_and_leak(
    img: Image.Image,
    preset: PresetDefinition,
    strength: float,
    rng: np.random.Generator,
) -> Image.Image:
    """Apply deterministic instant edge chemistry, haze, reticulation, and warm light leak."""
    ch = preset.chemistry
    ll = preset.light_leak
    edge_amt = ch.edge_streak * strength
    blotch_amt = ch.corner_blotch * strength
    haze_amt = ch.haze * strength
    retic_amt = ch.reticulation * strength
    leak_triggered = ll.chance > 0.0 and rng.random() < ll.chance
    leak_amt = ll.strength * strength if leak_triggered else 0.0

    if max(edge_amt, blotch_amt, haze_amt, retic_amt, leak_amt) <= 0.01:
        return img

    w, h = img.size
    mw, mh = 160, 120
    # Additive screen layer + subtle haze tint generated cleanly at 160x120 (~57 KB!)
    add_im = Image.new("RGB", (mw, mh), (0, 0, 0))
    draw = ImageDraw.Draw(add_im)

    if haze_amt > 0.01:
        hv = int(round(haze_amt * 68))
        draw.rectangle((0, 0, mw, mh), fill=(hv, hv, int(hv * 0.94)))

    if edge_amt > 0.01:
        side = int(rng.integers(0, 4))
        c_rgb = (int(42 * edge_amt), int(155 * edge_amt), int(185 * edge_amt))
        span = max(8, int(mw * (0.14 + 0.10 * edge_amt)))
        if side == 0:
            draw.rectangle((0, 0, span, mh), fill=c_rgb)
        elif side == 1:
            draw.rectangle((mw - span, 0, mw, mh), fill=c_rgb)
        elif side == 2:
            draw.rectangle((0, 0, mw, span), fill=c_rgb)
        else:
            draw.rectangle((0, mh - span, mw, mh), fill=c_rgb)

    if blotch_amt > 0.01:
        corners = [(0, 0), (mw, 0), (0, mh), (mw, mh)]
        n_spots = int(rng.integers(1, 3))
        for _ in range(n_spots):
            cx, cy = corners[int(rng.integers(0, 4))]
            cx += int(rng.integers(-16, 17))
            cy += int(rng.integers(-12, 13))
            rad = int(rng.integers(18, 36))
            col = (int(90 * blotch_amt), int(115 * blotch_amt), int(105 * blotch_amt))
            draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=col)

    if leak_amt > 0.01:
        side = int(rng.integers(0, 2))
        warm_a = (int(255 * leak_amt), int(96 * leak_amt), int(24 * leak_amt))
        warm_b = (int(255 * leak_amt), int(196 * leak_amt), int(70 * leak_amt))
        pos_y = int(rng.integers(15, mh - 15))
        if side == 0:
            draw.polygon([(0, max(0, pos_y - 38)), (46, pos_y), (0, min(mh, pos_y + 42))], fill=warm_a)
            draw.ellipse((-18, pos_y - 26, 26, pos_y + 26), fill=warm_b)
        else:
            draw.polygon([(mw, max(0, pos_y - 38)), (mw - 46, pos_y), (mw, min(mh, pos_y + 42))], fill=warm_a)
            draw.ellipse((mw - 26, pos_y - 26, mw + 18, pos_y + 26), fill=warm_b)

    add_im = add_im.filter(ImageFilter.GaussianBlur(radius=9))
    if retic_amt > 0.01:
        tex = rng.normal(0.0, retic_amt * 18.0, (mh, mw, 1))
        arr_a = np.clip(np.asarray(add_im, dtype=np.float32) + tex, 0, 255).astype(np.uint8)
        # Soften the low-res noise first: upscaling raw cell noise draws a visible lattice
        add_im = Image.fromarray(arr_a).filter(ImageFilter.GaussianBlur(radius=1.2))

    full_overlay = add_im.resize((w, h), Image.Resampling.BICUBIC)
    return ImageChops.screen(img, full_overlay)


def apply_seeded_grain(
    img: Image.Image,
    amount: float,
    grain_size: float,
    mono: bool,
    rng: np.random.Generator,
) -> Image.Image:
    """Seeded monochrome photographic grain, generated fresh for the whole frame.

    The noise field covers every pixel once (no repeating tile, which showed up
    as a woven cross-hatch), and is added equally to R, G and B so it never
    adds colour speckle. `mono` is kept for config compatibility; grain is
    always monochrome. Grain size is in pixels of a 1600 px wide image so a
    preset looks the same at every output size.
    """
    del mono
    if amount <= 0.01:
        return img
    w, h = img.size
    sigma = float(amount) * 28.0
    size_px = max(1.0, min(3.0, float(grain_size))) * max(0.5, w / 1600.0)
    gw = max(8, int(round(w / size_px)))
    gh = max(8, int(round(h / size_px)))
    field = rng.standard_normal((gh, gw), dtype=np.float32)
    if (gw, gh) != (w, h):
        # Bicubic keeps clumps round; bilinear would leave a faint pixel grid
        field = np.asarray(Image.fromarray(field, mode="F").resize((w, h), Image.Resampling.BICUBIC))
        std = float(field.std())
        if std > 1e-3:
            field = field / std
    noise_q = (field * (sigma * 16.0)).astype(np.int16)  # Q4 fixed point
    del field

    out = np.array(img, dtype=np.uint8, copy=True)
    strip = 81
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        sub = out[y0:y1].astype(np.int16)
        # Luminance weight /16: full in midtones, a floor of 5 in shadows, and fading to 0
        # towards white (grain near paper white can only darken, which reads as speckle)
        # int32: G*150 overflows int16 above G=218, which made grain flicker on bright walls
        s32 = sub.astype(np.int32)
        luma = (s32[..., 0] * 77 + s32[..., 1] * 150 + s32[..., 2] * 29) >> 8
        dist = np.abs(luma - 128)
        luma_w = 16 - ((dist * dist) >> 10)
        luma_w = np.where(luma < 128, np.maximum(5, luma_w), np.maximum(0, luma_w))
        scaled_n = ((noise_q[y0:y1].astype(np.int32) * luma_w + 128) >> 8).astype(np.int16)
        sub += scaled_n[:, :, None]
        np.clip(sub, 0, 255, out=sub)
        out[y0:y1] = sub.astype(np.uint8)
    return Image.fromarray(out)


def apply_dust_and_scratches(
    img: Image.Image,
    amount: float,
    rng: np.random.Generator,
) -> Image.Image:
    """Draw sparse seeded dust motes and micro hairline film scratches."""
    if amount <= 0.02:
        return img
    w, h = img.size
    out = img.copy()
    draw = ImageDraw.Draw(out)
    n_dust = max(2, int(round(amount * 26 * (w / 640.0))))
    n_scratches = max(0, int(round(amount * 5)))

    for _ in range(n_dust):
        x = int(rng.integers(0, w))
        y = int(rng.integers(0, h))
        rad = max(1, int(rng.integers(1, max(2, int(w / 500)))))
        is_light = rng.random() > 0.35
        col = (224, 220, 212) if is_light else (28, 26, 26)
        draw.ellipse((x - rad, y - rad, x + rad, y + rad), fill=col)

    for _ in range(n_scratches):
        x0 = int(rng.integers(int(w * 0.04), int(w * 0.96)))
        y0 = int(rng.integers(int(h * 0.05), int(h * 0.85)))
        length = int(rng.integers(max(12, h // 24), max(24, h // 8)))
        dx = int(rng.integers(-6, 7))
        col = (218, 214, 206) if rng.random() > 0.4 else (36, 34, 34)
        draw.line((x0, y0, x0 + dx, min(h - 1, y0 + length)), fill=col, width=max(1, w // 1200))
    return out
