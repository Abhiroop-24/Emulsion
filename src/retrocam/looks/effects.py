"""Procedural photographic effects, Polaroid 88x107mm card frame, and 7-segment date stamps."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont


_KRISTI_FONT = Path("/usr/share/fonts/truetype/kristi/Kristi.ttf")
_MONO_FONT = Path("/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Bold.ttf")

_GRAIN_TILE: np.ndarray | None = None
_VIGNETTE_CACHE: dict[tuple[int, int, int], np.ndarray] = {}


def _get_grain_tile() -> np.ndarray:
    global _GRAIN_TILE
    if _GRAIN_TILE is None:
        rng = np.random.default_rng(2026)
        _GRAIN_TILE = rng.normal(0.0, 1.0, (512, 512)).astype(np.float32)
    return _GRAIN_TILE


def apply_fade_blacks(img: Image.Image, lift: float) -> Image.Image:
    """Lift deep shadow floor for matte vintage/Polaroid faded blacks."""
    if lift <= 0.0:
        return img
    floor = int(round(max(0.0, min(0.25, lift)) * 255.0))
    scale = (255.0 - floor) / 255.0
    lut = [int(round(floor + i * scale)) for i in range(256)] * 3
    return img.point(lut)


def apply_soft_bloom(img: Image.Image, amount: float = 0.25, threshold: int = 200) -> Image.Image:
    """Low-res highlight halation/bloom (<0.08s at 5MP)."""
    if amount <= 0.0:
        return img
    w, h = img.size
    sw, sh = max(32, w // 8), max(24, h // 8)
    small = img.resize((sw, sh), Image.Resampling.BILINEAR)
    # Extract bright highlights and attenuate while still low-res (~230 KB vs 15 MB)
    scale_amt = min(1.0, amount)
    lut = [
        0 if i < threshold else int(((i - threshold) * 255 / max(1, 255 - threshold)) * scale_amt)
        for i in range(256)
    ] * 3
    bright = small.point(lut).filter(ImageFilter.GaussianBlur(radius=5))
    glow = bright.resize((w, h), Image.Resampling.BILINEAR)
    return ImageChops.screen(img, glow)


def apply_vignette(img: Image.Image, amount: float = 0.32) -> Image.Image:
    """Smooth radial darkening via cached uint8 Q8 mask (<0.20s at 5MP)."""
    if amount <= 0.0:
        return img
    w, h = img.size
    key = (w, h, int(round(amount * 100)))
    mask_u8 = _VIGNETTE_CACHE.get(key)
    if mask_u8 is None:
        mw, mh = 160, 120
        yy = np.linspace(-1.0, 1.0, mh, dtype=np.float32)[:, None]
        xx = np.linspace(-1.0, 1.0, mw, dtype=np.float32)[None, :]
        r2 = 0.5 * (xx * xx + yy * yy)
        gain_lr = np.clip(1.0 - amount * (0.45 * r2 + 0.55 * r2 * r2), 0.25, 1.0)
        q_lr = np.clip(gain_lr * 255.0 + 0.5, 0, 255).astype(np.uint8)
        mask_u8 = np.asarray(Image.fromarray(q_lr).resize((w, h), Image.Resampling.BILINEAR), dtype=np.uint8)
        if len(_VIGNETTE_CACHE) >= 3:
            _VIGNETTE_CACHE.clear()
        _VIGNETTE_CACHE[key] = mask_u8

    out = np.array(img, dtype=np.uint8, copy=True)
    strip = 81
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        sub = out[y0:y1].astype(np.uint32)
        sub *= mask_u8[y0:y1, :, None]
        sub += np.uint32(128)
        sub >>= np.uint32(8)
        np.clip(sub, 0, 255, out=sub)
        out[y0:y1] = sub.astype(np.uint8)
    return Image.fromarray(out)


def apply_film_grain(img: Image.Image, sigma: float = 6.0, monochrome: bool = False) -> Image.Image:
    """Memory-safe tiled grain overlay (<0.18s at 5MP)."""
    if sigma <= 0.0:
        return img
    tile = (_get_grain_tile() * float(sigma)).astype(np.int16)
    out = np.array(img, dtype=np.uint8, copy=True)
    h, w, _ = out.shape
    # Tile 512x512 noise cleanly over width
    reps_x = (w + 511) // 512
    row_tile = np.tile(tile, (1, reps_x))[:, :w]
    strip = 81
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        sh = y1 - y0
        noise_s = np.tile(row_tile, ((sh + 511) // 512, 1))[:sh]
        buf = out[y0:y1].astype(np.int16)
        if monochrome:
            buf += noise_s[:, :, None]
        else:
            # Slightly shifted channels give organic color dye cloud look
            buf[..., 0] += noise_s
            buf[..., 1] += np.roll(noise_s, 17, axis=1)
            buf[..., 2] += np.roll(noise_s, 37, axis=0)
        np.clip(buf, 0, 255, out=buf)
        out[y0:y1] = buf.astype(np.uint8)
    return Image.fromarray(out)


def apply_digicam_2000s(img: Image.Image, strength: float = 1.0) -> Image.Image:
    """2000s compact CCD look: punchy color/contrast, blown highlights, micro-sharpen halo, light noise."""
    s = max(0.0, min(1.0, float(strength)))
    if s <= 0.0:
        return img
    work = img
    # Slight CCD downscale-upscale texture when strong
    w, h = work.size
    if w >= 1200 and s >= 0.4:
        ccd_w, ccd_h = max(640, int(w * 0.62)), max(480, int(h * 0.62))
        small = work.resize((ccd_w, ccd_h), Image.Resampling.BILINEAR)
        work = small.resize((w, h), Image.Resampling.BICUBIC)
        small.close()
    work = ImageEnhance.Color(work).enhance(1.0 + 0.28 * s)
    work = ImageEnhance.Contrast(work).enhance(1.0 + 0.22 * s)
    # Slightly blown highlights via mild gamma/shoulder push
    lut = [min(255, int(round(255.0 * ((i / 255.0) ** (1.0 - 0.10 * s))))) for i in range(256)] * 3
    work = work.point(lut)
    work = apply_soft_bloom(work, amount=0.22 * s, threshold=210)
    work = apply_film_grain(work, sigma=4.5 * s, monochrome=False)
    return work


# 7-segment bitmasks: a(top), b(tr), c(br), d(bot), e(bl), f(tl), g(mid)
_SEG_DIGITS: dict[str, tuple[int, ...]] = {
    "0": (1, 1, 1, 1, 1, 1, 0),
    "1": (0, 1, 1, 0, 0, 0, 0),
    "2": (1, 1, 0, 1, 1, 0, 1),
    "3": (1, 1, 1, 1, 0, 0, 1),
    "4": (0, 1, 1, 0, 0, 1, 1),
    "5": (1, 0, 1, 1, 0, 1, 1),
    "6": (1, 0, 1, 1, 1, 1, 1),
    "7": (1, 1, 1, 0, 0, 0, 0),
    "8": (1, 1, 1, 1, 1, 1, 1),
    "9": (1, 1, 1, 1, 0, 1, 1),
    "'": (0, 0, 0, 0, 0, 1, 0),
    " ": (0, 0, 0, 0, 0, 0, 0),
}


def draw_seven_segment_date_stamp(
    img: Image.Image,
    dt: datetime,
    *,
    color: tuple[int, int, int] = (255, 118, 22),
) -> Image.Image:
    """Draw classic orange 7-segment LED date stamp ('YY MM DD) in bottom-right corner."""
    text = f"'{dt.strftime('%y %m %d')}"
    w, h = img.size
    digit_h = max(18, int(round(h * 0.036)))
    digit_w = max(10, int(round(digit_h * 0.56)))
    thick = max(2, int(round(digit_h * 0.14)))
    gap = max(3, int(round(digit_w * 0.35)))
    total_w = len(text) * (digit_w + gap) - gap
    x0 = w - total_w - max(18, int(round(w * 0.035)))
    y0 = h - digit_h - max(16, int(round(h * 0.035)))

    # Crop only the small bottom-right corner patch for RGBA glow compositing
    # (avoids allocating 60 MB of 5MP RGBA buffers on Pi 3B+ 905 MB RAM).
    pad = max(12, thick * 4)
    px0 = max(0, x0 - pad)
    py0 = max(0, y0 - pad)
    patch_w = w - px0
    patch_h = h - py0
    lx0 = x0 - px0
    ly0 = y0 - py0

    glow_layer = Image.new("RGBA", (patch_w, patch_h), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow_layer)
    half_h = digit_h // 2

    def _draw_chars(draw_ctx: ImageDraw.ImageDraw, col: tuple[int, ...], width_px: int) -> None:
        cx = lx0
        for ch in text:
            segs = _SEG_DIGITS.get(ch, (0,) * 7)
            if ch == "'":
                draw_ctx.rectangle((cx + digit_w // 2, ly0, cx + digit_w // 2 + width_px, ly0 + digit_h // 4), fill=col)
                cx += digit_w // 2 + gap
                continue
            a, b, c, d, e, f, g = segs
            if a:
                draw_ctx.line((cx + 1, ly0, cx + digit_w - 1, ly0), fill=col, width=width_px)
            if b:
                draw_ctx.line((cx + digit_w, ly0 + 1, cx + digit_w, ly0 + half_h - 1), fill=col, width=width_px)
            if c:
                draw_ctx.line((cx + digit_w, ly0 + half_h + 1, cx + digit_w, ly0 + digit_h - 1), fill=col, width=width_px)
            if d:
                draw_ctx.line((cx + 1, ly0 + digit_h, cx + digit_w - 1, ly0 + digit_h), fill=col, width=width_px)
            if e:
                draw_ctx.line((cx, ly0 + half_h + 1, cx, ly0 + digit_h - 1), fill=col, width=width_px)
            if f:
                draw_ctx.line((cx, ly0 + 1, cx, ly0 + half_h - 1), fill=col, width=width_px)
            if g:
                draw_ctx.line((cx + 1, ly0 + half_h, cx + digit_w - 1, ly0 + half_h), fill=col, width=width_px)
            cx += digit_w + gap

    _draw_chars(gdraw, (*color, 130), thick + 3)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=max(1.5, thick * 0.7)))
    _draw_chars(ImageDraw.Draw(glow_layer), (*color, 255), thick)

    patch_rgb = img.crop((px0, py0, w, h)).convert("RGBA")
    composited = Image.alpha_composite(patch_rgb, glow_layer).convert("RGB")
    out = img.copy()
    out.paste(composited, (px0, py0))
    return out


def apply_polaroid_frame(
    img: Image.Image,
    dt: datetime,
    *,
    show_caption: bool = True,
) -> Image.Image:
    """Crop 1:1 and mount inside an authentic 88x107 mm (79x79 mm opening) instant-film card."""
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    square = img.crop((left, top, left + side, top + side))

    # Proportional to 88mm x 107mm card with 79mm x 79mm photo window:
    # side_margin = 4.5 / 79, top_margin = 5.5 / 79, bottom_margin = 22.5 / 79
    pad_side = max(16, int(round(side * (4.5 / 79.0))))
    pad_top = max(18, int(round(side * (5.5 / 79.0))))
    pad_bottom = max(48, int(round(side * (22.5 / 79.0))))

    card_w = side + 2 * pad_side
    card_h = side + pad_top + pad_bottom
    card = Image.new("RGB", (card_w, card_h), (247, 245, 239))
    card.paste(square, (pad_side, pad_top))

    draw = ImageDraw.Draw(card)
    # Subtle inner edge shadow around image window
    draw.rectangle(
        (pad_side - 1, pad_top - 1, pad_side + side, pad_top + side),
        outline=(210, 206, 198),
        width=max(1, side // 640),
    )

    if show_caption:
        caption = dt.strftime("%d %b '%y")
        font_sz = max(22, int(round(pad_bottom * 0.48)))
        if _KRISTI_FONT.exists():
            font = ImageFont.truetype(str(_KRISTI_FONT), font_sz)
        else:
            font = ImageFont.load_default()
        bbox = draw.textbbox((0, 0), caption, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = (card_w - tw) // 2
        ty = pad_top + side + max(8, (pad_bottom - th) // 2 - bbox[1])
        draw.text((tx, ty), caption, fill=(46, 44, 42), font=font)
    return card
