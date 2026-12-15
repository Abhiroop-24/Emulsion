"""Procedural instant-film / 35mm frames (no brand logos) and date stamps."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


_KRISTI_FONT = Path("/usr/share/fonts/truetype/kristi/Kristi.ttf")

# Card tints: (base_rgb, border_shadow_rgb, ink_rgb)
_TINT_PALETTE: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]] = {
    "white": ((246, 245, 242), (208, 206, 200), (42, 42, 42)),
    "cream": ((243, 235, 216), (204, 194, 174), (50, 44, 38)),
    "aged": ((230, 218, 190), (186, 174, 148), (62, 52, 40)),
    "black": ((22, 22, 24), (48, 48, 52), (205, 202, 194)),
}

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
    """Draw classic orange 7-segment LED date stamp ('YY MM DD) in bottom-right corner patch."""
    text = f"'{dt.strftime('%y %m %d')}"
    w, h = img.size
    digit_h = max(16, int(round(h * 0.036)))
    digit_w = max(9, int(round(digit_h * 0.56)))
    thick = max(2, int(round(digit_h * 0.14)))
    gap = max(3, int(round(digit_w * 0.35)))
    total_w = len(text) * (digit_w + gap) - gap
    x0 = w - total_w - max(16, int(round(w * 0.035)))
    y0 = h - digit_h - max(14, int(round(h * 0.035)))

    pad = max(10, thick * 4)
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


def _center_crop_aspect(img: Image.Image, target_w_ratio: float, target_h_ratio: float) -> Image.Image:
    w, h = img.size
    desired = target_w_ratio / target_h_ratio
    current = w / max(1, h)
    if abs(current - desired) < 0.01:
        return img
    if current > desired:
        new_w = max(16, int(round(h * desired)))
        left = (w - new_w) // 2
        return img.crop((left, 0, left + new_w, h))
    new_h = max(16, int(round(w / desired)))
    top = (h - new_h) // 2
    return img.crop((0, top, w, top + new_h))


def _apply_paper_texture(card: Image.Image, base_rgb: tuple[int, int, int], rng: np.random.Generator) -> Image.Image:
    """Subtle cardstock fiber tooth rendered at small size and tiled gently without 5MP float bloat."""
    w, h = card.size
    tw, th = 128, 128
    # Small tile in int16 around 0
    tooth = rng.normal(0.0, 2.2, (th, tw, 1))
    arr = np.asarray(card, dtype=np.uint8)
    tile_i8 = np.clip(tooth, -8, 8).astype(np.int16)
    reps_x = (w + tw - 1) // tw
    row_t = np.tile(tile_i8, (1, reps_x, 1))[:, :w, :]
    out = arr.copy()
    strip = 81
    # Apply only where pixels closely match card tint so photo opening isn't touched!
    b_r, b_g, b_b = base_rgb
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        sh = y1 - y0
        t_s = np.tile(row_t, ((sh + th - 1) // th, 1, 1))[:sh]
        sub = out[y0:y1]
        is_card = (
            (np.abs(sub[..., 0].astype(np.int16) - b_r) < 4)
            & (np.abs(sub[..., 1].astype(np.int16) - b_g) < 4)
            & (np.abs(sub[..., 2].astype(np.int16) - b_b) < 4)
        )
        mod = np.clip(sub.astype(np.int16) + t_s, 0, 255).astype(np.uint8)
        sub[is_card] = mod[is_card]
    return Image.fromarray(out)


def apply_procedural_frame(
    img: Image.Image,
    style: str,
    tint: str,
    dt: datetime,
    *,
    caption_text: str | None = None,
    rng: np.random.Generator | None = None,
) -> Image.Image:
    """Render Square Classic (88x107), Mini Portrait (54x86), Wide Landscape (108x86), or 35mm Sprocket border."""
    if style == "none":
        return img

    if style == "sprocket_35mm":
        w, h = img.size
        band = max(18, int(round(h * 0.088)))
        strip_w, strip_h = w, h + 2 * band
        film = Image.new("RGB", (strip_w, strip_h), (14, 14, 15))
        film.paste(img, (0, band))
        draw = ImageDraw.Draw(film)
        hole_w = max(8, int(round(band * 0.42)))
        hole_h = max(11, int(round(band * 0.54)))
        pitch = max(hole_w + 8, int(round(hole_w * 2.15)))
        hole_col = (232, 232, 232)
        for hx in range(max(6, hole_w // 2), strip_w - hole_w, pitch):
            ty = (band - hole_h) // 2
            by = band + h + (band - hole_h) // 2
            draw.rounded_rectangle((hx, ty, hx + hole_w, ty + hole_h), radius=max(2, hole_w // 5), fill=hole_col)
            draw.rounded_rectangle((hx, by, hx + hole_w, by + hole_h), radius=max(2, hole_w // 5), fill=hole_col)
        return film

    base_rgb, shadow_rgb, ink_rgb = _TINT_PALETTE.get(tint, _TINT_PALETTE["white"])

    if style == "square_classic":
        # ~79x79 opening on ~88x107 card
        window = _center_crop_aspect(img, 79.0, 79.0)
        iw, ih = window.size
        pad_side = max(12, int(round(iw * (4.5 / 79.0))))
        pad_top = max(14, int(round(iw * (5.5 / 79.0))))
        pad_bottom = max(36, int(round(iw * (22.5 / 79.0))))
    elif style == "mini_portrait":
        # ~46x62 (3:4 portrait) opening on ~54x86 card
        window = _center_crop_aspect(img, 46.0, 62.0)
        iw, ih = window.size
        pad_side = max(12, int(round(iw * (4.0 / 46.0))))
        pad_top = max(14, int(round(ih * (5.0 / 62.0))))
        pad_bottom = max(34, int(round(ih * (19.0 / 62.0))))
    elif style == "wide_landscape":
        # ~99x62 wide opening on ~108x86 card
        window = _center_crop_aspect(img, 99.0, 62.0)
        iw, ih = window.size
        pad_side = max(12, int(round(iw * (4.5 / 99.0))))
        pad_top = max(14, int(round(ih * (5.0 / 62.0))))
        pad_bottom = max(34, int(round(ih * (19.0 / 62.0))))
    else:
        return img

    card_w = iw + 2 * pad_side
    card_h = ih + pad_top + pad_bottom
    card = Image.new("RGB", (card_w, card_h), base_rgb)
    card.paste(window, (pad_side, pad_top))

    if rng is not None and tint != "black":
        card = _apply_paper_texture(card, base_rgb, rng)

    draw = ImageDraw.Draw(card)
    # Recessed window bevel shadow around opening
    bevel = max(1, iw // 500)
    draw.rectangle(
        (pad_side - bevel, pad_top - bevel, pad_side + iw, pad_top + ih),
        outline=shadow_rgb,
        width=bevel,
    )
    # Soft outer cardstock perimeter hairline
    draw.rectangle((0, 0, card_w - 1, card_h - 1), outline=shadow_rgb, width=1)

    if caption_text:
        font_sz = max(18, int(round(pad_bottom * 0.46)))
        if _KRISTI_FONT.exists():
            font = ImageFont.truetype(str(_KRISTI_FONT), font_sz)
        else:
            font = ImageFont.load_default()
        bbox = draw.textbbox((0, 0), caption_text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = (card_w - tw) // 2
        ty = pad_top + ih + max(6, (pad_bottom - th) // 2 - bbox[1])
        draw.text((tx, ty), caption_text, fill=ink_rgb, font=font)

    return card


def apply_polaroid_frame(
    img: Image.Image,
    dt: datetime,
    *,
    show_caption: bool = True,
) -> Image.Image:
    """Backwards-compatible wrapper rendering square_classic white card."""
    cap = dt.strftime("%d.%m.%y") if show_caption else None
    return apply_procedural_frame(img, "square_classic", "white", dt, caption_text=cap)
