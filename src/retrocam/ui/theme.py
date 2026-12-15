"""Modern strict-monochrome design system (Dark & Light modes) and 3x supersampled icons."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from PIL import Image, ImageDraw
import pygame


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


DARK_PALETTE = UiPalette(
    mode="dark",
    bg=(0, 0, 0),
    surface=(20, 20, 22),
    surface_alt=(32, 32, 36),
    surface_hover=(50, 50, 56),
    pill_bg=(26, 26, 30),
    border_dim=(52, 52, 58),
    border_mid=(104, 104, 112),
    border_bright=(236, 236, 240),
    fg=(248, 248, 250),
    text_sec=(176, 176, 184),
    text_muted=(118, 118, 126),
    selected_bg=(246, 246, 248),
    selected_fg=(10, 10, 12),
    bar_rgba=(8, 8, 10, 198),
    scrim_rgba=(12, 12, 14, 232),
    card_shadow=(0, 0, 0, 110),
)

LIGHT_PALETTE = UiPalette(
    mode="light",
    bg=(242, 242, 245),
    surface=(255, 255, 255),
    surface_alt=(228, 228, 234),
    surface_hover=(214, 214, 222),
    pill_bg=(234, 234, 240),
    border_dim=(204, 204, 212),
    border_mid=(148, 148, 158),
    border_bright=(20, 20, 24),
    fg=(14, 14, 18),
    text_sec=(82, 82, 92),
    text_muted=(128, 128, 138),
    selected_bg=(16, 16, 20),
    selected_fg=(255, 255, 255),
    bar_rgba=(248, 248, 250, 216),
    scrim_rgba=(246, 246, 249, 238),
    card_shadow=(0, 0, 0, 42),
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
GRID = 8


def _find_font(candidates: tuple[str, ...]) -> str | None:
    for p in candidates:
        if Path(p).exists():
            return p
    return None


_SANS_REG = _find_font((
    "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
    "/usr/share/fonts/opentype/inter/Inter-Medium.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
))
_SANS_BOLD = _find_font((
    "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
))
_MONO_BOLD = _find_font((
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
))
_MONO_REG = _find_font((
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Medium.ttf",
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
))


class ThemeFonts:
    """Modern editorial & camera typography scaled cleanly for 640x480 and 320x240."""

    def __init__(self) -> None:
        self.title = self._load(_SANS_BOLD, 20, bold=True)
        self.subtitle = self._load(_SANS_BOLD, 16, bold=True)
        self.card_title = self._load(_SANS_BOLD, 13, bold=True)
        self.body = self._load(_SANS_REG, 15, bold=False)
        self.body_bold = self._load(_SANS_BOLD, 15, bold=True)
        self.badge = self._load(_MONO_BOLD, 12, bold=True)
        self.micro = self._load(_SANS_BOLD, 11, bold=True)
        self.readout = self._load(_MONO_BOLD, 16, bold=True)
        self.readout_sm = self._load(_MONO_REG, 12, bold=False)
        self.countdown = self._load(_MONO_BOLD, 88, bold=True)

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


def draw_panel(
    surf: pygame.Surface,
    rect: pygame.Rect,
    *,
    palette: UiPalette = DARK_PALETTE,
    state: str = "normal",
    radius: int = 10,
    border_width: int = 1,
    translucent: bool = False,
) -> tuple[int, int, int]:
    """Draw a modern rounded monochrome card/pill and return foreground text RGB."""
    if state == "selected":
        bg, border, fg = palette.selected_bg, palette.selected_bg, palette.selected_fg
    elif state == "active":
        bg, border, fg = palette.fg, palette.fg, palette.bg
    elif state == "hover":
        bg, border, fg = palette.surface_hover, palette.border_bright, palette.fg
    elif state == "disabled":
        bg = palette.surface_alt
        border = palette.border_dim
        fg = palette.text_muted
    else:
        bg, border, fg = palette.surface, palette.border_dim, palette.fg

    if translucent and state not in ("selected", "active"):
        alpha = 188 if palette.mode == "dark" else 208
        ov = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
        pygame.draw.rect(ov, (*bg, alpha), ov.get_rect(), border_radius=radius)
        if border_width > 0:
            pygame.draw.rect(ov, (*border, 220), ov.get_rect(), width=border_width, border_radius=radius)
        surf.blit(ov, rect.topleft)
        return fg

    pygame.draw.rect(surf, bg, rect, border_radius=radius)
    if border_width > 0 and state != "selected":
        pygame.draw.rect(surf, border, rect, width=border_width, border_radius=radius)
    return fg


def draw_alpha_rect(
    surf: pygame.Surface,
    rect: pygame.Rect,
    rgba: tuple[int, int, int, int],
    *,
    radius: int = 0,
) -> None:
    overlay = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
    if radius > 0:
        pygame.draw.rect(overlay, rgba, overlay.get_rect(), border_radius=radius)
    else:
        overlay.fill(rgba)
    surf.blit(overlay, rect.topleft)


def draw_toggle_switch(
    surf: pygame.Surface,
    rect: pygame.Rect,
    on: bool,
    palette: UiPalette,
) -> None:
    """Modern monochrome sliding pill toggle switch."""
    track_col = palette.fg if on else palette.surface_alt
    border_col = palette.fg if on else palette.border_mid
    knob_col = palette.bg if on else palette.text_sec
    rad = rect.height // 2
    pygame.draw.rect(surf, track_col, rect, border_radius=rad)
    pygame.draw.rect(surf, border_col, rect, width=1, border_radius=rad)
    knob_r = max(4, rad - 3)
    kx = (rect.right - rad) if on else (rect.x + rad)
    pygame.draw.circle(surf, knob_col, (kx, rect.centery), knob_r)


def draw_slider_bar(
    surf: pygame.Surface,
    rect: pygame.Rect,
    fraction: float,
    palette: UiPalette,
) -> None:
    """Modern monochrome slider track + fill + precision thumb."""
    f = max(0.0, min(1.0, float(fraction)))
    track_h = 6
    ty = rect.centery - track_h // 2
    track_r = pygame.Rect(rect.x, ty, rect.width, track_h)
    pygame.draw.rect(surf, palette.surface_alt, track_r, border_radius=3)
    fill_w = max(6, int(round(rect.width * f)))
    pygame.draw.rect(surf, palette.fg, pygame.Rect(rect.x, ty, fill_w, track_h), border_radius=3)
    kx = max(rect.x + 7, min(rect.right - 7, rect.x + int(round(rect.width * f))))
    pygame.draw.circle(surf, palette.bg, (kx, rect.centery), 9)
    pygame.draw.circle(surf, palette.fg, (kx, rect.centery), 7)


_ICON_CACHE: dict[tuple[str, int, tuple[int, int, int]], pygame.Surface] = {}


def _render_icon_surface(name: str, size: int, color: tuple[int, int, int]) -> pygame.Surface:
    """Render anti-aliased precision monochrome icon via 3x supersampled Pillow canvas."""
    s = max(12, int(size))
    scale = 3
    W = s * scale
    C = W / 2.0
    col = (*color, 255)
    im = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    lw = max(2, int(round(scale * max(1.5, s * 0.085))))

    if name == "settings":
        # Crisp modern 8-tooth involute gear cog with clean hollow bore
        teeth = 8
        r_outer = W * 0.44
        r_root = W * 0.325
        r_bore = W * 0.165
        pts: list[tuple[float, float]] = []
        step_ang = (2.0 * math.pi) / teeth
        for i in range(teeth):
            a0 = i * step_ang
            # Base-to-tip trapezoidal cog profile
            a1 = a0 - step_ang * 0.24
            a2 = a0 - step_ang * 0.13
            a3 = a0 + step_ang * 0.13
            a4 = a0 + step_ang * 0.24
            for ang, rad in ((a1, r_root), (a2, r_outer), (a3, r_outer), (a4, r_root)):
                pts.append((C + math.cos(ang) * rad, C + math.sin(ang) * rad))
        d.polygon(pts, fill=col)
        # Cut hollow center bore to transparent (and subtle inner chamfer ring)
        d.ellipse((C - r_bore, C - r_bore, C + r_bore, C + r_bore), fill=(0, 0, 0, 0))

    elif name == "shutter":
        r1 = W * 0.44
        r2 = W * 0.30
        d.ellipse((C - r1, C - r1, C + r1, C + r1), outline=col, width=max(3, int(lw * 1.1)))
        d.ellipse((C - r2, C - r2, C + r2, C + r2), fill=col)

    elif name == "presets":
        # Modern overlapping 3-card / filter prism glyph
        r = W * 0.26
        d.rounded_rectangle((C - r * 1.15, C - r * 0.9, C + r * 0.45, C + r * 0.7), radius=scale * 2, outline=col, width=lw)
        d.rounded_rectangle((C - r * 0.45, C - r * 0.6, C + r * 1.15, C + r * 1.0), radius=scale * 2, fill=(0, 0, 0, 0), outline=col, width=lw)
        d.ellipse((C + r * 0.15, C - r * 0.05, C + r * 0.65, C + r * 0.45), fill=col)

    elif name in ("star", "star_filled"):
        r_out = W * 0.44
        r_in = W * 0.19
        pts = []
        for i in range(10):
            ang = -math.pi / 2.0 + i * (math.pi / 5.0)
            rad = r_out if (i % 2 == 0) else r_in
            pts.append((C + math.cos(ang) * rad, C + math.sin(ang) * rad))
        if name == "star_filled":
            d.polygon(pts, fill=col)
        else:
            d.polygon(pts, outline=col, width=lw)

    elif name == "moon":
        # Modern crescent glyph for Dark mode
        r = W * 0.38
        d.ellipse((C - r, C - r, C + r, C + r), fill=col)
        d.ellipse((C - r * 0.25, C - r * 1.15, C + r * 1.3, C + r * 0.45), fill=(0, 0, 0, 0))

    elif name == "sun":
        # Modern minimal sun glyph for Light mode
        r_c = W * 0.20
        d.ellipse((C - r_c, C - r_c, C + r_c, C + r_c), outline=col, width=lw)
        for i in range(8):
            ang = i * math.pi / 4.0
            x1 = C + math.cos(ang) * (W * 0.29)
            y1 = C + math.sin(ang) * (W * 0.29)
            x2 = C + math.cos(ang) * (W * 0.41)
            y2 = C + math.sin(ang) * (W * 0.41)
            d.line((x1, y1, x2, y2), fill=col, width=lw)

    elif name == "gallery":
        pad = W * 0.14
        d.rounded_rectangle((pad, pad + 3, W - pad, W - pad - 3), radius=scale * 2, outline=col, width=lw)
        # Mountain & sun silhouette inside frame
        d.polygon([(pad + 6, W - pad - 6), (C - 4, C - 2), (C + 4, W - pad - 6)], fill=col)
        d.polygon([(C - 2, W - pad - 6), (C + 9, C - 8), (W - pad - 6, W - pad - 6)], fill=col)
        d.ellipse((C + 5, pad + 9, C + 12, pad + 16), fill=col)

    elif name == "timer":
        r = W * 0.35
        cy = C + W * 0.05
        d.ellipse((C - r, cy - r, C + r, cy + r), outline=col, width=lw)
        d.line((C, cy, C, cy - r * 0.58), fill=col, width=lw)
        d.line((C, cy, C + r * 0.45, cy + r * 0.2), fill=col, width=lw)
        d.line((C - W * 0.12, cy - r - W * 0.08, C + W * 0.12, cy - r - W * 0.08), fill=col, width=lw)

    elif name == "warn":
        d.polygon([(C, W * 0.12), (W * 0.10, W * 0.86), (W * 0.90, W * 0.86)], outline=col, width=lw)
        d.line((C, W * 0.38, C, W * 0.62), fill=col, width=lw)
        d.ellipse((C - lw * 0.55, W * 0.70, C + lw * 0.55, W * 0.70 + lw * 1.1), fill=col)

    elif name == "menu":
        gap = W * 0.08
        box = W * 0.24
        for dy in (-1, 1):
            for dx in (-1, 1):
                x0 = C + dx * gap - (box if dx < 0 else 0)
                y0 = C + dy * gap - (box if dy < 0 else 0)
                d.rounded_rectangle((x0, y0, x0 + box, y0 + box), radius=scale, outline=col, width=lw)

    elif name == "sliders":
        for i, kx in enumerate((0.35, 0.68, 0.48)):
            yy = W * (0.28 + i * 0.22)
            d.line((W * 0.14, yy, W * 0.86, yy), fill=col, width=max(2, lw - 1))
            d.ellipse((W * kx - lw * 1.2, yy - lw * 1.2, W * kx + lw * 1.2, yy + lw * 1.2), fill=col)

    elif name == "back":
        d.line((W * 0.64, W * 0.22, W * 0.32, C), fill=col, width=lw)
        d.line((W * 0.32, C, W * 0.64, W * 0.78), fill=col, width=lw)

    elif name == "chevron_r":
        d.line((W * 0.36, W * 0.22, W * 0.68, C), fill=col, width=lw)
        d.line((W * 0.68, C, W * 0.36, W * 0.78), fill=col, width=lw)

    elif name == "trash":
        d.line((W * 0.22, W * 0.28, W * 0.78, W * 0.28), fill=col, width=lw)
        d.rounded_rectangle((W * 0.36, W * 0.16, W * 0.64, W * 0.28), radius=2, outline=col, width=lw)
        d.rounded_rectangle((W * 0.28, W * 0.28, W * 0.72, W * 0.84), radius=scale, outline=col, width=lw)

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
    """Blit cached anti-aliased vector icon centered at (cx, cy)."""
    s = max(12, int(size))
    key = (name, s, color)
    cached = _ICON_CACHE.get(key)
    if cached is None:
        cached = _render_icon_surface(name, s, color)
        if len(_ICON_CACHE) > 256:
            _ICON_CACHE.clear()
        _ICON_CACHE[key] = cached
    surf.blit(cached, cached.get_rect(center=(cx, cy)))
