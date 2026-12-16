"""RetroCam monochrome design system (Dark & Light), cached AA shapes, text and icons.

Everything expensive (anti-aliased rounded panels, translucent overlays, gradients,
text and icons) is rendered once and cached, so a frame is mostly cheap blits; this
keeps the UI smooth on a Raspberry Pi 3B+.

Design tokens
-------------
* Spacing scale: 4 / 8 / 12 / 16 / 24 / 32 px (``SP``)
* Radii: 6 (small chips/badges) / 10 (buttons, rows) / 14 (cards, sheets) / pill
* Type: Inter for UI text, JetBrains Mono only for numeric camera readouts
* Hairline borders (1 px) everywhere; the selected/active state is always an
  inverted fill (white on black in Dark, black on white in Light)
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
from PIL import Image, ImageDraw
import pygame


# --------------------------------------------------------------------------- tokens

SP = (0, 4, 8, 12, 16, 24, 32)
R_SM = 6
R_MD = 10
R_LG = 14
HEADER_H = 56
GRID = 8


@dataclass(frozen=True)
class UiPalette:
    mode: str
    bg: tuple[int, int, int]
    surface: tuple[int, int, int]
    surface_alt: tuple[int, int, int]
    surface_hover: tuple[int, int, int]
    pill_bg: tuple[int, int, int]
    border_dim: tuple[int, int, int]
    border_mid: tuple[int, int, int]
    border_bright: tuple[int, int, int]
    fg: tuple[int, int, int]
    text_sec: tuple[int, int, int]
    text_muted: tuple[int, int, int]
    selected_bg: tuple[int, int, int]
    selected_fg: tuple[int, int, int]
    bar_rgba: tuple[int, int, int, int]
    scrim_rgba: tuple[int, int, int, int]
    card_shadow: tuple[int, int, int, int]
    chip_rgba: tuple[int, int, int, int] = (12, 12, 12, 160)
    dim_rgba: tuple[int, int, int, int] = (0, 0, 0, 170)
    mat: tuple[int, int, int] = (14, 14, 14)


DARK_PALETTE = UiPalette(
    mode="dark",
    bg=(8, 8, 8),
    surface=(22, 22, 22),
    surface_alt=(32, 32, 32),
    surface_hover=(42, 42, 42),
    pill_bg=(28, 28, 28),
    border_dim=(44, 44, 44),
    border_mid=(78, 78, 78),
    border_bright=(236, 236, 236),
    fg=(245, 245, 245),
    text_sec=(170, 170, 170),
    text_muted=(112, 112, 112),
    selected_bg=(245, 245, 245),
    selected_fg=(10, 10, 10),
    bar_rgba=(0, 0, 0, 175),
    scrim_rgba=(18, 18, 18, 238),
    card_shadow=(0, 0, 0, 120),
    chip_rgba=(10, 10, 10, 165),
    dim_rgba=(0, 0, 0, 175),
    mat=(14, 14, 14),
)

LIGHT_PALETTE = UiPalette(
    mode="light",
    bg=(241, 241, 241),
    surface=(255, 255, 255),
    surface_alt=(232, 232, 232),
    surface_hover=(224, 224, 224),
    pill_bg=(236, 236, 236),
    border_dim=(220, 220, 220),
    border_mid=(184, 184, 184),
    border_bright=(18, 18, 18),
    fg=(14, 14, 14),
    text_sec=(86, 86, 86),
    text_muted=(140, 140, 140),
    selected_bg=(14, 14, 14),
    selected_fg=(255, 255, 255),
    bar_rgba=(250, 250, 250, 200),
    scrim_rgba=(252, 252, 252, 244),
    card_shadow=(0, 0, 0, 40),
    chip_rgba=(255, 255, 255, 200),
    dim_rgba=(0, 0, 0, 120),
    mat=(228, 228, 228),
)


def get_palette(mode: str) -> UiPalette:
    return LIGHT_PALETTE if mode == "light" else DARK_PALETTE


# Legacy constants retained for non-themed references
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
SURFACE = DARK_PALETTE.surface
SURFACE_ALT = DARK_PALETTE.surface_alt
SURFACE_HOVER = DARK_PALETTE.surface_hover
BORDER_DIM = DARK_PALETTE.border_dim
BORDER_MID = DARK_PALETTE.border_mid
BORDER_BRIGHT = DARK_PALETTE.border_bright
TEXT_SEC = DARK_PALETTE.text_sec
TEXT_MUTED = DARK_PALETTE.text_muted
SELECTED_BG = DARK_PALETTE.selected_bg
SELECTED_FG = DARK_PALETTE.selected_fg
SCRIM_RGBA = DARK_PALETTE.scrim_rgba
BAR_RGBA = DARK_PALETTE.bar_rgba


# --------------------------------------------------------------------------- fonts

def _find_font(candidates: tuple[str, ...]) -> str | None:
    # Optional override dir (dev machines without the Pi's system fonts)
    extra = os.environ.get("RETROCAM_FONT_DIR")
    if extra:
        for p in candidates:
            alt = Path(extra) / Path(p).name
            if alt.exists():
                return str(alt)
    for p in candidates:
        if Path(p).exists():
            return p
    return None


_INTER = "/usr/share/fonts/opentype/inter/"
_JBM = "/usr/share/fonts/truetype/jetbrains-mono/"
_DJV = "/usr/share/fonts/truetype/dejavu/"

_SANS_REG = _find_font((_INTER + "Inter-Regular.otf", _DJV + "DejaVuSans.ttf"))
_SANS_MED = _find_font((_INTER + "Inter-Medium.otf", _INTER + "Inter-Regular.otf", _DJV + "DejaVuSans.ttf"))
_SANS_BOLD = _find_font((_INTER + "Inter-SemiBold.otf", _INTER + "Inter-Bold.otf", _DJV + "DejaVuSans-Bold.ttf"))
_MONO_BOLD = _find_font((_JBM + "JetBrainsMono-Bold.ttf", _DJV + "DejaVuSansMono-Bold.ttf"))
_MONO_REG = _find_font((_JBM + "JetBrainsMono-Medium.ttf", _JBM + "JetBrainsMono-Regular.ttf", _DJV + "DejaVuSansMono.ttf"))


class ThemeFonts:
    """Type scale (640x480 logical canvas)."""

    def __init__(self) -> None:
        self.display = self._load(_SANS_BOLD, 22, bold=True)      # screen titles
        self.title = self._load(_SANS_BOLD, 18, bold=True)        # dialog titles
        self.subtitle = self._load(_SANS_BOLD, 15, bold=True)     # section / big values
        self.value = self._load(_SANS_BOLD, 19, bold=True)        # quick-menu values
        self.card_title = self._load(_SANS_BOLD, 13, bold=True)
        self.card_title_sm = self._load(_SANS_BOLD, 12, bold=True)
        self.body = self._load(_SANS_MED, 14, bold=False)
        self.body_bold = self._load(_SANS_BOLD, 14, bold=True)
        self.caption = self._load(_SANS_REG, 12, bold=False)
        self.badge = self._load(_SANS_BOLD, 12, bold=True)        # chips / buttons
        self.micro = self._load(_SANS_BOLD, 10, bold=True)        # tracked eyebrows
        self.readout = self._load(_MONO_BOLD, 16, bold=True)
        self.readout_lg = self._load(_MONO_BOLD, 22, bold=True)
        self.readout_sm = self._load(_MONO_REG, 12, bold=False)
        self.countdown = self._load(_MONO_BOLD, 76, bold=True)

    @staticmethod
    def _load(path: str | None, size: int, bold: bool) -> pygame.font.Font:
        if path:
            return pygame.font.Font(path, size)
        return pygame.font.SysFont("dejavusans", size, bold=bold)


@dataclass(frozen=True)
class HitBox:
    rect: pygame.Rect
    action: str
    payload: object = None


# --------------------------------------------------------------------------- text

_TEXT_CACHE: dict[tuple, pygame.Surface] = {}


def render_text(
    font: pygame.font.Font,
    text: str,
    color: tuple[int, int, int],
    tracking: int = 0,
) -> pygame.Surface:
    """Cached anti-aliased text; ``tracking`` adds px between glyphs (for eyebrows)."""
    key = (id(font), text, color, tracking)
    s = _TEXT_CACHE.get(key)
    if s is not None:
        return s
    if tracking <= 0 or len(text) < 2:
        s = font.render(text, True, color)
    else:
        glyphs = [font.render(ch, True, color) for ch in text]
        w = sum(g.get_width() for g in glyphs) + tracking * (len(glyphs) - 1)
        s = pygame.Surface((max(1, w), font.get_height()), pygame.SRCALPHA)
        x = 0
        for g in glyphs:
            s.blit(g, (x, 0))
            x += g.get_width() + tracking
    if len(_TEXT_CACHE) > 900:
        _TEXT_CACHE.clear()
    _TEXT_CACHE[key] = s
    return s


def text_width(font: pygame.font.Font, text: str, tracking: int = 0) -> int:
    return font.size(text)[0] + (tracking * (len(text) - 1) if tracking > 0 and len(text) > 1 else 0)


def fit_text(font: pygame.font.Font, text: str, max_w: int, tracking: int = 0) -> str:
    """Truncate with an ellipsis so ``text`` fits in ``max_w`` px."""
    if max_w <= 0 or text_width(font, text, tracking) <= max_w:
        return text
    t = text
    while t and text_width(font, t.rstrip() + "…", tracking) > max_w:
        t = t[:-1]
    return (t.rstrip() + "…") if t else ""


def blit_text(
    surf: pygame.Surface,
    font: pygame.font.Font,
    text: str,
    color: tuple[int, int, int],
    *,
    topleft: tuple[int, int] | None = None,
    center: tuple[int, int] | None = None,
    midleft: tuple[int, int] | None = None,
    midright: tuple[int, int] | None = None,
    max_w: int | None = None,
    tracking: int = 0,
) -> pygame.Rect:
    if max_w is not None:
        text = fit_text(font, text, max_w, tracking)
    s = render_text(font, text, color, tracking)
    if center is not None:
        r = s.get_rect(center=center)
    elif midleft is not None:
        r = s.get_rect(midleft=midleft)
    elif midright is not None:
        r = s.get_rect(midright=midright)
    else:
        r = s.get_rect(topleft=topleft or (0, 0))
    surf.blit(s, r)
    return r


# --------------------------------------------------------------------------- shapes

_SHAPE_CACHE: dict[tuple, pygame.Surface] = {}
_SS = 3  # supersampling factor for anti-aliased shapes


def _cache_put(key: tuple, s: pygame.Surface) -> pygame.Surface:
    if len(_SHAPE_CACHE) > 420:
        _SHAPE_CACHE.clear()
    _SHAPE_CACHE[key] = s
    return s


def _rgba(c: tuple[int, ...] | None) -> tuple[int, int, int, int] | None:
    if c is None:
        return None
    return (c[0], c[1], c[2], c[3] if len(c) > 3 else 255)


def rrect_surface(
    w: int,
    h: int,
    radius: int,
    fill: tuple[int, ...] | None,
    border: tuple[int, ...] | None = None,
    border_w: int = 1,
) -> pygame.Surface:
    """Cached anti-aliased rounded rectangle (RGBA) with optional hairline border."""
    w, h = max(1, int(w)), max(1, int(h))
    radius = max(0, min(int(radius), min(w, h) // 2))
    fill_c, border_c = _rgba(fill), _rgba(border)
    key = ("rr", w, h, radius, fill_c, border_c, border_w)
    s = _SHAPE_CACHE.get(key)
    if s is not None:
        return s
    if radius == 0:
        s = pygame.Surface((w, h), pygame.SRCALPHA)
        if fill_c:
            s.fill(fill_c)
        if border_c and border_w > 0:
            pygame.draw.rect(s, border_c, s.get_rect(), border_w)
        return _cache_put(key, s)
    W, H, R = w * _SS, h * _SS, radius * _SS
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if border_c and border_w > 0:
        d.rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=border_c)
        bw = border_w * _SS
        inner = fill_c if fill_c else (0, 0, 0, 0)
        if fill_c is None or fill_c[3] < 255:
            # punch a hole first so translucent fills don't sit on top of the border colour
            d.rounded_rectangle((bw, bw, W - 1 - bw, H - 1 - bw), radius=max(0, R - bw), fill=(0, 0, 0, 0))
        if fill_c:
            d.rounded_rectangle((bw, bw, W - 1 - bw, H - 1 - bw), radius=max(0, R - bw), fill=inner)
    elif fill_c:
        d.rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=fill_c)
    im = im.resize((w, h), Image.Resampling.LANCZOS)
    s = pygame.image.frombuffer(im.tobytes(), (w, h), "RGBA").convert_alpha()
    return _cache_put(key, s)


def draw_rrect(
    surf: pygame.Surface,
    rect: pygame.Rect,
    fill: tuple[int, ...] | None,
    *,
    radius: int = R_MD,
    border: tuple[int, ...] | None = None,
    border_w: int = 1,
) -> None:
    surf.blit(rrect_surface(rect.width, rect.height, radius, fill, border, border_w), rect.topleft)


def circle_surface(d: int, fill: tuple[int, ...] | None, border: tuple[int, ...] | None = None, border_w: int = 1) -> pygame.Surface:
    return rrect_surface(d, d, d // 2, fill, border, border_w)


def draw_circle(surf: pygame.Surface, center: tuple[int, int], radius: int, fill, border=None, border_w: int = 1) -> None:
    s = circle_surface(radius * 2, fill, border, border_w)
    surf.blit(s, s.get_rect(center=center))


def draw_vgradient(
    surf: pygame.Surface,
    rect: pygame.Rect,
    rgb: tuple[int, int, int],
    alpha_top: int,
    alpha_bottom: int,
) -> None:
    """Cached vertical alpha gradient (used for camera HUD edge shading)."""
    key = ("vg", rect.width, rect.height, rgb, alpha_top, alpha_bottom)
    s = _SHAPE_CACHE.get(key)
    if s is None:
        s = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
        h = max(1, rect.height - 1)
        for y in range(rect.height):
            t = y / h
            # ease so the fade looks natural rather than banded
            t = t * t * (3 - 2 * t)
            a = int(round(alpha_top + (alpha_bottom - alpha_top) * t))
            pygame.draw.line(s, (*rgb, a), (0, y), (rect.width, y))
        _cache_put(key, s)
    surf.blit(s, rect.topleft)


def draw_alpha_rect(
    surf: pygame.Surface,
    rect: pygame.Rect,
    rgba: tuple[int, int, int, int],
    *,
    radius: int = 0,
) -> None:
    """Translucent (optionally rounded) rectangle; cached, no per-frame allocation.

    Square overlays use surface-level alpha (much cheaper to blit than per-pixel alpha).
    """
    if radius > 0:
        surf.blit(rrect_surface(rect.width, rect.height, radius, rgba), rect.topleft)
        return
    key = ("flat", rect.width, rect.height, tuple(rgba))
    s = _SHAPE_CACHE.get(key)
    if s is None:
        s = pygame.Surface((max(1, rect.width), max(1, rect.height)))
        s.fill(rgba[:3])
        s.set_alpha(rgba[3])
        _cache_put(key, s)
    surf.blit(s, rect.topleft)


def corner_mask(w: int, h: int, radius: int, color: tuple[int, int, int]) -> pygame.Surface:
    """Cached overlay that paints ``color`` outside a rounded rect: rounds image corners."""
    key = ("cm", w, h, radius, tuple(color))
    s = _SHAPE_CACHE.get(key)
    if s is not None:
        return s
    W, H, R = w * _SS, h * _SS, radius * _SS
    im = Image.new("RGBA", (W, H), (*color, 255))
    ImageDraw.Draw(im).rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=(0, 0, 0, 0))
    im = im.resize((w, h), Image.Resampling.LANCZOS)
    s = pygame.image.frombuffer(im.tobytes(), (w, h), "RGBA").convert_alpha()
    return _cache_put(key, s)


def draw_scrim(surf: pygame.Surface, palette: UiPalette) -> None:
    """Full-screen dim behind modal dialogs and sheets."""
    draw_alpha_rect(surf, surf.get_rect(), palette.dim_rgba)


def state_colors(palette: UiPalette, state: str) -> tuple[tuple[int, int, int], tuple[int, int, int] | None, tuple[int, int, int]]:
    """(fill, border, foreground) for a control state."""
    if state in ("selected", "active"):
        return palette.selected_bg, None, palette.selected_fg
    if state == "hover":
        return palette.surface_hover, palette.border_mid, palette.fg
    if state == "disabled":
        return palette.surface, palette.border_dim, palette.text_muted
    return palette.surface, palette.border_dim, palette.fg


def draw_panel(
    surf: pygame.Surface,
    rect: pygame.Rect,
    *,
    palette: UiPalette = DARK_PALETTE,
    state: str = "normal",
    radius: int = R_MD,
    border_width: int = 1,
    translucent: bool = False,
) -> tuple[int, int, int]:
    """Draw a rounded monochrome card / pill; return the matching foreground RGB."""
    fill, border, fg = state_colors(palette, state)
    if border_width <= 0:
        border = None
    if translucent and state not in ("selected", "active"):
        f = palette.chip_rgba if state == "normal" else (*fill, palette.chip_rgba[3])
        b = (*palette.border_mid, 120) if border is not None else None
        draw_rrect(surf, rect, f, radius=radius, border=b, border_w=border_width)
        return fg
    draw_rrect(surf, rect, fill, radius=radius, border=border, border_w=max(1, border_width))
    return fg


def draw_button(
    surf: pygame.Surface,
    rect: pygame.Rect,
    palette: UiPalette,
    font: pygame.font.Font | None = None,
    label: str | None = None,
    *,
    icon: str | None = None,
    icon_size: int = 16,
    variant: str = "secondary",
    selected: bool = False,
    disabled: bool = False,
    hover: bool = False,
    radius: int | None = None,
    translucent: bool = False,
) -> tuple[int, int, int]:
    """Pill / rounded button with optional leading icon. ``variant``: primary|secondary|ghost."""
    rad = rect.height // 2 if radius is None else radius
    if disabled:
        st = "disabled"
    elif selected or variant == "primary":
        st = "selected"
    elif hover:
        st = "hover"
    else:
        st = "normal"
    if variant == "ghost" and st in ("normal", "disabled"):
        fg = palette.fg if st == "normal" else palette.text_muted
    else:
        fg = draw_panel(surf, rect, palette=palette, state=st, radius=rad, translucent=translucent)
    gap = 6
    lw = text_width(font, label) if (font and label) else 0
    total = (icon_size if icon else 0) + (gap if icon and label else 0) + lw
    x = rect.centerx - total // 2
    if icon:
        draw_icon(surf, icon, x + icon_size // 2, rect.centery, icon_size, fg)
        x += icon_size + gap
    if font and label:
        s = render_text(font, label, fg)
        surf.blit(s, s.get_rect(midleft=(x, rect.centery)))
    return fg


def draw_toggle_switch(
    surf: pygame.Surface,
    rect: pygame.Rect,
    on: bool,
    palette: UiPalette,
) -> None:
    """Monochrome pill switch: filled track + inverted knob when on."""
    h = rect.height
    if on:
        draw_rrect(surf, rect, palette.fg, radius=h // 2)
        knob_c = palette.bg
        kx = rect.right - h // 2
    else:
        draw_rrect(surf, rect, palette.surface_alt, radius=h // 2, border=palette.border_mid)
        knob_c = palette.text_sec
        kx = rect.x + h // 2
    draw_circle(surf, (kx, rect.centery), max(4, h // 2 - 3), knob_c)


def draw_slider_bar(
    surf: pygame.Surface,
    rect: pygame.Rect,
    fraction: float,
    palette: UiPalette,
) -> None:
    """Thin track + filled portion + round thumb with a hairline ring."""
    f = max(0.0, min(1.0, float(fraction)))
    th = 4
    track = pygame.Rect(rect.x, rect.centery - th // 2, rect.width, th)
    draw_rrect(surf, track, palette.surface_alt if palette.mode == "light" else palette.border_dim, radius=2)
    kx = rect.x + int(round(rect.width * f))
    if kx - rect.x >= 2:
        draw_rrect(surf, pygame.Rect(rect.x, track.y, kx - rect.x, th), palette.fg, radius=2)
    kx = max(rect.x + 9, min(rect.right - 9, kx))
    draw_circle(surf, (kx, rect.centery), 9, palette.fg, palette.bg, 2)


def draw_hairline(surf: pygame.Surface, palette: UiPalette, x0: int, x1: int, y: int) -> None:
    pygame.draw.line(surf, palette.border_dim, (x0, y), (x1, y), 1)


# --------------------------------------------------------------------------- icons

_ICON_CACHE: dict[tuple[str, int, tuple[int, int, int]], pygame.Surface] = {}


def _render_icon_surface(name: str, size: int, color: tuple[int, int, int]) -> pygame.Surface:
    """Render an anti-aliased monochrome line icon via a 3x supersampled Pillow canvas."""
    s = max(10, int(size))
    scale = 3
    W = s * scale
    C = W / 2.0
    col = (*color, 255)
    clear = (0, 0, 0, 0)
    im = Image.new("RGBA", (W, W), clear)
    d = ImageDraw.Draw(im)
    lw = max(2, int(round(scale * max(1.4, s * 0.085))))

    def poly_line(pts: list[tuple[float, float]]) -> None:
        d.line(pts, fill=col, width=lw, joint="curve")
        r = lw / 2.0
        for px, py in (pts[0], pts[-1]):
            d.ellipse((px - r, py - r, px + r, py + r), fill=col)

    if name == "settings":
        teeth = 8
        r_outer = W * 0.46
        r_root = W * 0.35
        r_bore = W * 0.15
        pts: list[tuple[float, float]] = []
        step_ang = (2.0 * math.pi) / teeth
        for i in range(teeth):
            a0 = i * step_ang
            for ang, rad in (
                (a0 - step_ang * 0.26, r_root),
                (a0 - step_ang * 0.14, r_outer),
                (a0 + step_ang * 0.14, r_outer),
                (a0 + step_ang * 0.26, r_root),
            ):
                pts.append((C + math.cos(ang) * rad, C + math.sin(ang) * rad))
        d.polygon(pts, fill=col)
        d.ellipse((C - r_bore, C - r_bore, C + r_bore, C + r_bore), fill=clear)

    elif name == "shutter":
        r1 = W * 0.44
        r2 = W * 0.30
        d.ellipse((C - r1, C - r1, C + r1, C + r1), outline=col, width=max(3, int(lw * 1.1)))
        d.ellipse((C - r2, C - r2, C + r2, C + r2), fill=col)

    elif name == "presets":
        # three overlapping circles: a "colour filter" mark
        r = W * 0.22
        for ox, oy in ((-0.13, 0.09), (0.13, 0.09), (0.0, -0.13)):
            cx, cy = C + W * ox, C + W * oy
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=lw)

    elif name in ("star", "star_filled"):
        r_out = W * 0.46
        r_in = W * 0.20
        pts = []
        for i in range(10):
            ang = -math.pi / 2.0 + i * (math.pi / 5.0)
            rad = r_out if (i % 2 == 0) else r_in
            pts.append((C + math.cos(ang) * rad, C + math.sin(ang) * rad + W * 0.03))
        if name == "star_filled":
            d.polygon(pts, fill=col)
        else:
            d.line(pts + [pts[0]], fill=col, width=lw, joint="curve")

    elif name == "moon":
        r = W * 0.36
        d.ellipse((C - r, C - r, C + r, C + r), fill=col)
        d.ellipse((C - r * 0.2, C - r * 1.25, C + r * 1.35, C + r * 0.35), fill=clear)

    elif name == "sun":
        r_c = W * 0.18
        d.ellipse((C - r_c, C - r_c, C + r_c, C + r_c), fill=col)
        for i in range(8):
            ang = i * math.pi / 4.0
            d.line(
                (C + math.cos(ang) * W * 0.31, C + math.sin(ang) * W * 0.31,
                 C + math.cos(ang) * W * 0.43, C + math.sin(ang) * W * 0.43),
                fill=col, width=lw,
            )

    elif name == "gallery":
        pad = W * 0.12
        d.rounded_rectangle((pad, pad + W * 0.06, W - pad, W - pad - W * 0.06), radius=scale * 3, outline=col, width=lw)
        base = W - pad - W * 0.06 - lw
        d.polygon([(pad + lw, base), (C - W * 0.06, C - W * 0.02), (C + W * 0.12, base)], fill=col)
        d.polygon([(C, base), (C + W * 0.16, C + W * 0.05), (W - pad - lw, base)], fill=col)
        rr = W * 0.065
        d.ellipse((C + W * 0.12 - rr, pad + W * 0.22 - rr, C + W * 0.12 + rr, pad + W * 0.22 + rr), fill=col)

    elif name == "timer":
        r = W * 0.36
        cy = C + W * 0.05
        d.ellipse((C - r, cy - r, C + r, cy + r), outline=col, width=lw)
        d.line((C, cy, C, cy - r * 0.55), fill=col, width=lw)
        d.line((C, cy, C + r * 0.42, cy + r * 0.18), fill=col, width=lw)
        d.line((C - W * 0.11, cy - r - W * 0.07, C + W * 0.11, cy - r - W * 0.07), fill=col, width=lw)

    elif name == "warn":
        poly_line([(C, W * 0.12), (W * 0.08, W * 0.86), (W * 0.92, W * 0.86), (C, W * 0.12)])
        d.line((C, W * 0.38, C, W * 0.60), fill=col, width=lw)
        rr = lw * 0.7
        d.ellipse((C - rr, W * 0.72 - rr, C + rr, W * 0.72 + rr), fill=col)

    elif name in ("menu", "grid"):
        gap = W * 0.07
        box = W * 0.29
        for dy in (-1, 1):
            for dx in (-1, 1):
                x0 = C + dx * gap - (box if dx < 0 else 0)
                y0 = C + dy * gap - (box if dy < 0 else 0)
                d.rounded_rectangle((x0, y0, x0 + box, y0 + box), radius=scale * 2, outline=col, width=lw)

    elif name == "sliders":
        for i, kx in enumerate((0.34, 0.66, 0.46)):
            yy = W * (0.24 + i * 0.26)
            d.line((W * 0.10, yy, W * 0.90, yy), fill=col, width=max(2, lw - 1))
            rr = lw * 1.5
            d.ellipse((W * kx - rr, yy - rr, W * kx + rr, yy + rr), fill=col)

    elif name in ("back", "chevron_l"):
        poly_line([(W * 0.62, W * 0.20), (W * 0.32, C), (W * 0.62, W * 0.80)])

    elif name == "chevron_r":
        poly_line([(W * 0.38, W * 0.20), (W * 0.68, C), (W * 0.38, W * 0.80)])

    elif name == "chevron_u":
        poly_line([(W * 0.20, W * 0.62), (C, W * 0.32), (W * 0.80, W * 0.62)])

    elif name == "chevron_d":
        poly_line([(W * 0.20, W * 0.38), (C, W * 0.68), (W * 0.80, W * 0.38)])

    elif name == "check":
        poly_line([(W * 0.20, W * 0.52), (W * 0.42, W * 0.74), (W * 0.82, W * 0.28)])

    elif name == "plus":
        d.line((W * 0.18, C, W * 0.82, C), fill=col, width=lw)
        d.line((C, W * 0.18, C, W * 0.82), fill=col, width=lw)

    elif name == "minus":
        d.line((W * 0.18, C, W * 0.82, C), fill=col, width=lw)

    elif name == "info":
        r = W * 0.42
        d.ellipse((C - r, C - r, C + r, C + r), outline=col, width=lw)
        d.line((C, W * 0.44, C, W * 0.72), fill=col, width=lw)
        rr = lw * 0.7
        d.ellipse((C - rr, W * 0.30 - rr, C + rr, W * 0.30 + rr), fill=col)

    elif name == "trash":
        d.line((W * 0.18, W * 0.26, W * 0.82, W * 0.26), fill=col, width=lw)
        d.line((W * 0.40, W * 0.14, W * 0.60, W * 0.14), fill=col, width=lw)
        d.rounded_rectangle((W * 0.26, W * 0.26, W * 0.74, W * 0.86), radius=scale * 2, outline=col, width=lw)
        d.line((W * 0.43, W * 0.42, W * 0.43, W * 0.72), fill=col, width=max(2, lw - 1))
        d.line((W * 0.57, W * 0.42, W * 0.57, W * 0.72), fill=col, width=max(2, lw - 1))

    elif name == "power":
        r = W * 0.36
        d.arc((C - r, C - r + W * 0.04, C + r, C + r + W * 0.04), start=-58, end=238, fill=col, width=lw)
        d.line((C, W * 0.10, C, W * 0.46), fill=col, width=lw)

    elif name == "develop":
        # instant print with emerging image
        d.rounded_rectangle((W * 0.20, W * 0.10, W * 0.80, W * 0.90), radius=scale * 2, outline=col, width=lw)
        d.rectangle((W * 0.30, W * 0.20, W * 0.70, W * 0.62), fill=col)

    elif name == "frame":
        d.rounded_rectangle((W * 0.18, W * 0.12, W * 0.82, W * 0.88), radius=scale * 2, outline=col, width=lw)
        d.rectangle((W * 0.30, W * 0.24, W * 0.70, W * 0.64), outline=col, width=max(2, lw - 1))

    elif name == "zoom":
        r = W * 0.27
        cx, cy = W * 0.43, W * 0.43
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=lw)
        poly_line([(cx + r * 0.72, cy + r * 0.72), (W * 0.84, W * 0.84)])
        d.line((cx - r * 0.45, cy, cx + r * 0.45, cy), fill=col, width=max(2, lw - 1))
        d.line((cx, cy - r * 0.45, cx, cy + r * 0.45), fill=col, width=max(2, lw - 1))

    elif name == "burst":
        for i, o in enumerate((0.0, 0.11, 0.22)):
            x0, y0 = W * (0.12 + o), W * (0.34 - o)
            box = (x0, y0, x0 + W * 0.52, y0 + W * 0.42)
            if i == 2:
                d.rounded_rectangle(box, radius=scale * 2, fill=col)
            else:
                d.rounded_rectangle(box, radius=scale * 2, outline=col, width=max(2, lw - 1))

    elif name in ("flash", "flash_off"):
        bolt = [
            (W * 0.58, W * 0.08), (W * 0.24, W * 0.56), (W * 0.47, W * 0.56),
            (W * 0.40, W * 0.92), (W * 0.76, W * 0.42), (W * 0.53, W * 0.42),
        ]
        d.polygon(bolt, fill=col)
        if name == "flash_off":
            d.line((W * 0.14, W * 0.14, W * 0.86, W * 0.86), fill=clear, width=lw * 2 + scale * 2)
            d.line((W * 0.14, W * 0.14, W * 0.86, W * 0.86), fill=col, width=lw)

    elif name == "close":
        d.line((W * 0.24, W * 0.24, W * 0.76, W * 0.76), fill=col, width=lw)
        d.line((W * 0.76, W * 0.24, W * 0.24, W * 0.76), fill=col, width=lw)

    elif name == "restart":
        r = W * 0.34
        d.arc((C - r, C - r, C + r, C + r), start=-60, end=250, fill=col, width=lw)
        # arrowhead at the arc's open end (top right)
        import math as _m
        a = _m.radians(-60)
        ex, ey = C + r * _m.cos(a), C + r * _m.sin(a)
        h = W * 0.17
        d.polygon([(ex + h * 0.55, ey - h * 0.65), (ex + h * 0.45, ey + h * 0.55), (ex - h * 0.7, ey - h * 0.05)], fill=col)

    elif name == "phone":
        d.rounded_rectangle((W * 0.28, W * 0.08, W * 0.72, W * 0.92), radius=scale * 3, outline=col, width=lw)
        d.line((W * 0.44, W * 0.80, W * 0.56, W * 0.80), fill=col, width=lw)

    elif name == "wifi":
        for i, r in enumerate((0.44, 0.30, 0.16)):
            rr = W * r
            d.arc((C - rr, W * 0.74 - rr, C + rr, W * 0.74 + rr), start=225, end=315, fill=col, width=lw)
        rr = lw * 0.9
        d.ellipse((C - rr, W * 0.76 - rr, C + rr, W * 0.76 + rr), fill=col)

    down = im.resize((s, s), Image.Resampling.LANCZOS)
    return pygame.image.frombuffer(down.tobytes(), (s, s), "RGBA").convert_alpha()


def draw_icon(
    surf: pygame.Surface,
    name: str,
    cx: int,
    cy: int,
    size: int,
    color: tuple[int, int, int],
) -> None:
    """Blit a cached anti-aliased vector icon centred at (cx, cy)."""
    s = max(10, int(size))
    key = (name, s, tuple(color[:3]))
    cached = _ICON_CACHE.get(key)
    if cached is None:
        cached = _render_icon_surface(name, s, tuple(color[:3]))
        if len(_ICON_CACHE) > 300:
            _ICON_CACHE.clear()
        _ICON_CACHE[key] = cached
    surf.blit(cached, cached.get_rect(center=(cx, cy)))
