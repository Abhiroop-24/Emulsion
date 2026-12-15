"""Strict black/white/grey Sony-style design system, typography, and vector icons."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import pygame


# Strict monochrome UI palette: live camera feed is the only color on screen
BLACK = (0, 0, 0)
SURFACE = (20, 20, 20)
SURFACE_ALT = (34, 34, 34)
SURFACE_HOVER = (52, 52, 52)
BORDER_DIM = (78, 78, 78)
BORDER_MID = (130, 130, 130)
BORDER_BRIGHT = (225, 225, 225)
WHITE = (255, 255, 255)
TEXT_SEC = (192, 192, 192)
TEXT_MUTED = (128, 128, 128)
SELECTED_BG = (244, 244, 244)
SELECTED_FG = (0, 0, 0)
SCRIM_RGBA = (0, 0, 0, 196)
BAR_RGBA = (0, 0, 0, 210)

GRID = 8


def _find_font(candidates: tuple[str, ...]) -> str | None:
    for p in candidates:
        if Path(p).exists():
            return p
    return None


_SANS_REG = _find_font((
    "/usr/share/fonts/opentype/inter/Inter-Medium.otf",
    "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
))
_SANS_BOLD = _find_font((
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
    "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
))
_MONO_BOLD = _find_font((
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
))
_MONO_REG = _find_font((
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
))


class ThemeFonts:
    """Cached typography scale sized to stay crisp even when scaled to 320x240."""

    def __init__(self) -> None:
        self.title = self._load(_SANS_BOLD, 22, bold=True)
        self.body = self._load(_SANS_REG, 17, bold=False)
        self.body_bold = self._load(_SANS_BOLD, 17, bold=True)
        self.badge = self._load(_MONO_BOLD, 14, bold=True)
        self.readout = self._load(_MONO_BOLD, 17, bold=True)
        self.readout_sm = self._load(_MONO_REG, 14, bold=False)
        self.countdown = self._load(_MONO_BOLD, 84, bold=True)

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
    state: str = "normal",
    radius: int = 4,
    border_width: int = 1,
) -> tuple[int, int, int]:
    """Draw a monochrome widget box and return the matching foreground text color."""
    if state == "selected":
        bg, border, fg = SELECTED_BG, WHITE, SELECTED_FG
    elif state == "active":
        bg, border, fg = WHITE, WHITE, BLACK
    elif state == "hover":
        bg, border, fg = SURFACE_HOVER, BORDER_BRIGHT, WHITE
    elif state == "disabled":
        bg, border, fg = (14, 14, 14), (48, 48, 48), (92, 92, 92)
    else:
        bg, border, fg = SURFACE, BORDER_DIM, WHITE

    pygame.draw.rect(surf, bg, rect, border_radius=radius)
    pygame.draw.rect(surf, border, rect, width=border_width, border_radius=radius)
    return fg


def draw_alpha_rect(surf: pygame.Surface, rect: pygame.Rect, rgba: tuple[int, int, int, int]) -> None:
    overlay = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
    overlay.fill(rgba)
    surf.blit(overlay, rect.topleft)


def draw_icon(surf: pygame.Surface, name: str, cx: int, cy: int, size: int, color: tuple[int, int, int]) -> None:
    """Crisp geometric vector icons drawn in code (scale cleanly across 640x480 and 320x240)."""
    r = max(4, size // 2)
    if name == "shutter":
        pygame.draw.circle(surf, color, (cx, cy), r, 2)
        pygame.draw.circle(surf, color, (cx, cy), max(3, r - 5))
    elif name == "menu":
        # 2x2 grid icon
        s = max(3, r // 2)
        gap = 2
        for dy in (-1, 1):
            for dx in (-1, 1):
                rx = cx + (dx * (s // 2 + gap)) - s // 2
                ry = cy + (dy * (s // 2 + gap)) - s // 2
                pygame.draw.rect(surf, color, (rx, ry, s, s), 2)
    elif name == "gallery":
        pygame.draw.rect(surf, color, (cx - r, cy - r + 2, r * 2, r * 2 - 4), 2)
        pts = [(cx - 3, cy - 4), (cx - 3, cy + 4), (cx + 5, cy)]
        pygame.draw.polygon(surf, color, pts)
    elif name == "settings":
        pygame.draw.circle(surf, color, (cx, cy), max(3, r // 2), 2)
        for i in range(6):
            import math
            ang = i * math.pi / 3.0
            x1 = int(cx + math.cos(ang) * (r - 2))
            y1 = int(cy + math.sin(ang) * (r - 2))
            x2 = int(cx + math.cos(ang) * (r + 1))
            y2 = int(cy + math.sin(ang) * (r + 1))
            pygame.draw.line(surf, color, (x1, y1), (x2, y2), 2)
    elif name == "timer":
        pygame.draw.circle(surf, color, (cx, cy + 1), r - 1, 2)
        pygame.draw.line(surf, color, (cx, cy + 1), (cx, cy - r + 4), 2)
        pygame.draw.line(surf, color, (cx, cy + 1), (cx + r - 4, cy + 1), 2)
        pygame.draw.line(surf, color, (cx - 3, cy - r), (cx + 3, cy - r), 2)
    elif name == "wifi":
        for rad in (r, max(4, int(r * 0.62))):
            rect = pygame.Rect(cx - rad, cy - rad + 3, rad * 2, rad * 2)
            pygame.draw.arc(surf, color, rect, 0.75, 2.39, 2)
        pygame.draw.circle(surf, color, (cx, cy + 4), 2)
    elif name == "cloud":
        pygame.draw.rect(surf, color, (cx - r, cy - 2, r * 2, r), 2, border_radius=4)
        pygame.draw.line(surf, color, (cx, cy + 2), (cx, cy - r), 2)
        pygame.draw.line(surf, color, (cx, cy - r), (cx - 3, cy - r + 3), 2)
        pygame.draw.line(surf, color, (cx, cy - r), (cx + 3, cy - r + 3), 2)
    elif name == "warn":
        pts = [(cx, cy - r), (cx - r, cy + r - 2), (cx + r, cy + r - 2)]
        pygame.draw.polygon(surf, color, pts, 2)
        pygame.draw.line(surf, color, (cx, cy - 2), (cx, cy + 2), 2)
        pygame.draw.circle(surf, color, (cx, cy + 5), 1)
    elif name == "trash":
        pygame.draw.line(surf, color, (cx - r + 1, cy - r + 3), (cx + r - 1, cy - r + 3), 2)
        pygame.draw.rect(surf, color, (cx - r + 3, cy - r + 4, (r - 3) * 2, r * 2 - 5), 2)
    elif name == "back":
        pygame.draw.line(surf, color, (cx + 4, cy - 5), (cx - 4, cy), 2)
        pygame.draw.line(surf, color, (cx - 4, cy), (cx + 4, cy + 5), 2)
