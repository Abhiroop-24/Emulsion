"""RetroCam UI screens: strict monochrome design (Dark & Light), 640x480 logical canvas.

Layout conventions (see ``retrocam.ui.theme`` for tokens):
* Full screens share one header: 22 px title at x=16, actions right-aligned, a
  hairline at y=56, content from y=64, 16 px outer margins.
* Selected / active state is always an inverted fill; hover is a lighter surface.
* Every hitbox is the exact rect that is drawn for it.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import numpy as np
from PIL import Image
import pygame

from retrocam.camera.controls import format_shutter_us
from retrocam.config.presets_schema import PresetDefinition
from retrocam.config.schema import RetroCamConfig
from retrocam.looks.registry import render_preset_thumbnail
from retrocam.storage.db import PhotoRecord
from retrocam.system.monitor import SystemStats
from retrocam.web.qr import encode as qr_encode
from retrocam.ui.state import (
    AppScreen,
    METERING_LABELS,
    PRESET_GROUPS,
    UiState,
)
from retrocam.ui.theme import (
    HEADER_H,
    R_LG,
    R_MD,
    R_SM,
    HitBox,
    ThemeFonts,
    UiPalette,
    blit_text,
    corner_mask,
    draw_alpha_rect,
    draw_button,
    draw_circle,
    draw_hairline,
    draw_icon,
    draw_panel,
    draw_rrect,
    draw_scrim,
    draw_slider_bar,
    draw_toggle_switch,
    draw_vgradient,
    fit_text,
    get_palette,
    render_text,
    text_width,
)


_ASSETS_DIR = Path(__file__).resolve().parents[3] / "assets"

_W, _H = 640, 480
_M = 16  # outer margin

# Preset card geometry (4 per page)
_CARD_W, _CARD_H = 132, 148
_THUMB = (120, 90)
_CARD_GAP = 8
_CARDS_X0 = 44
_CARDS_Y = 106

_GROUP_NAMES = {"A": "Instant", "B": "B&W", "C": "Faded", "D": "Film", "E": "Digital", "": "Natural"}
_HUD_LIGHT = (255, 255, 255)


def _scene_label(state: UiState) -> str:
    if state.mode == "manual":
        return "Manual"
    if state.scene_key == "auto":
        return "Auto"
    return state.scene_key.replace("_", " ").title()


def _wb_label(state: UiState) -> str:
    return f"{state.wb_kelvin}K" if state.wb_kelvin else state.wb_preset.replace("_", " ").title()


def _on_off(v: bool) -> str:
    return "On" if v else "Off"


FRESH_FADE_SEC = 1.6
FRESH_HOLD_ALPHA = 0.72


def develop_veil(rec: PhotoRecord, state: UiState, instant: bool, now_mono: float) -> tuple[float, str | None]:
    """How much of a fresh photo is still hidden (0..1) and the badge text.

    While the Look renders the photo stays veiled ("Developing"); once the final
    JPEG lands it fades in. Instant presets keep their slower milky reveal.
    Photos from before this session are never veiled.
    """
    start = state.fresh_photos.get(rec.rel_path)
    if start is None:
        return 0.0, None
    if rec.render_state == "pending":
        if instant:
            end = state.recent_instant_rel_paths.get(rec.rel_path, start + state.developing_duration_sec)
            frac = (end - now_mono) / max(0.5, state.developing_duration_sec)
            return max(FRESH_HOLD_ALPHA, min(1.0, frac)), "Developing"
        return FRESH_HOLD_ALPHA, "Developing"
    done = state.fresh_done.setdefault(rec.rel_path, now_mono)
    if instant:
        end = max(state.recent_instant_rel_paths.get(rec.rel_path, 0.0), done + 2.0)
        rem = end - now_mono
        if rem <= 0:
            return 0.0, None
        frac = min(1.0, rem / max(0.5, state.developing_duration_sec))
        return frac, f"Developing  {rem:.1f}s"
    t = now_mono - done
    if t >= FRESH_FADE_SEC:
        return 0.0, None
    return FRESH_HOLD_ALPHA * (1.0 - t / FRESH_FADE_SEC) ** 1.5, None


def _fmt_captured(rec: PhotoRecord) -> tuple[str, str]:
    """('15 Dec 2026', '19:36') from the record timestamp, falling back to the filename."""
    try:
        dt = datetime.fromisoformat(rec.captured_at[:19])
        return dt.strftime("%d %b %Y").lstrip("0"), dt.strftime("%H:%M")
    except (ValueError, TypeError):
        return rec.filename.rsplit(".", 1)[0], ""


class UiRenderer:
    """Renders all RetroCam screens with cached thumbnails, text and shapes."""

    def __init__(self, cfg: RetroCamConfig) -> None:
        self.cfg = cfg
        self.fonts: ThemeFonts | None = None
        self._thumb_cache: dict[str, pygame.Surface] = {}
        self._full_cache: tuple[str, pygame.Surface] | None = None
        self._veils: dict[tuple[tuple[int, int], tuple[int, ...]], pygame.Surface] = {}
        self._preset_ref_img: Image.Image | None = None
        self._preset_thumb_cache: dict[str, pygame.Surface] = {}
        self._hist_surf: pygame.Surface | None = None
        self._has_frame = False

    # ------------------------------------------------------------------ helpers

    def _ensure_fonts(self) -> ThemeFonts:
        if self.fonts is None:
            self.fonts = ThemeFonts()
        return self.fonts

    def _preset_def(self, pid: str) -> PresetDefinition:
        return self.cfg.presets.presets.get(pid, self.cfg.presets.presets["none"])

    def _filtered_preset_ids(self, state: UiState) -> list[str]:
        all_ids = self.cfg.presets.ordered_ids
        if state.preset_group == "FAV":
            favs = [pid for pid in state.favorites if pid in self.cfg.presets.presets]
            return favs if favs else ["none"]
        if state.preset_group == "ALL":
            return list(all_ids)
        return [pid for pid in all_ids if self._preset_def(pid).group_code == state.preset_group]

    def _get_preset_thumb_surface(self, pid: str, size: tuple[int, int] = _THUMB) -> pygame.Surface:
        key = f"{pid}:{size[0]}x{size[1]}"
        cached = self._preset_thumb_cache.get(key)
        if cached is not None:
            return cached
        if self._preset_ref_img is None:
            ref_path = _ASSETS_DIR / "preset_ref.jpg"
            if ref_path.exists():
                with Image.open(ref_path) as im:
                    self._preset_ref_img = im.convert("RGB")
            else:
                from retrocam.camera.fake_backend import make_fixture_scene
                self._preset_ref_img = Image.fromarray(make_fixture_scene(320, 240))
        thumb_im = render_preset_thumbnail(
            self._preset_ref_img,
            self._preset_def(pid),
            thumb_size=size,
            luts_dir=_ASSETS_DIR / "luts",
            fill=True,
            frames=False,
        )
        surf = pygame.image.frombuffer(thumb_im.tobytes(), thumb_im.size, "RGB").convert()
        self._preset_thumb_cache[key] = surf
        return surf

    @staticmethod
    def _hover(rect: pygame.Rect, state: UiState) -> bool:
        return bool(state.hover_pos and rect.collidepoint(state.hover_pos))

    def _btn_state(self, rect: pygame.Rect, state: UiState, *, selected: bool = False, disabled: bool = False) -> str:
        if disabled:
            return "disabled"
        if selected:
            return "selected"
        if self._hover(rect, state):
            return "hover"
        return "normal"

    def _load_thumb_surface(
        self, path_str: str, size: tuple[int, int], *, cover: bool = False, radius: int = 0
    ) -> pygame.Surface | None:
        p = Path(path_str)
        try:
            mtime = p.stat().st_mtime_ns  # a Look render replaces the file: reload it
        except OSError:
            return None
        key = f"{path_str}:{mtime}:{size[0]}x{size[1]}:{int(cover)}:{radius}"
        cached = self._thumb_cache.get(key)
        if cached is not None:
            return cached
        try:
            with Image.open(p) as im:
                rgb = im.convert("RGB")
            if cover:
                tw, th = size
                sw, sh = rgb.size
                scale = max(tw / sw, th / sh)
                rgb = rgb.resize((max(tw, int(sw * scale + 0.5)), max(th, int(sh * scale + 0.5))), Image.Resampling.BILINEAR)
                l = (rgb.size[0] - tw) // 2
                t = (rgb.size[1] - th) // 2
                rgb = rgb.crop((l, t, l + tw, t + th))
            else:
                rgb.thumbnail(size, Image.Resampling.BILINEAR)
            if radius > 0:
                # bake anti-aliased rounded corners into an RGBA surface (4x supersampled mask)
                from PIL import ImageDraw
                mw, mh = rgb.size[0] * 4, rgb.size[1] * 4
                mask = Image.new("L", (mw, mh), 0)
                ImageDraw.Draw(mask).rounded_rectangle((0, 0, mw - 1, mh - 1), radius=radius * 4, fill=255)
                rgba = rgb.convert("RGBA")
                rgba.putalpha(mask.resize(rgb.size, Image.Resampling.LANCZOS))
                surf = pygame.image.frombuffer(rgba.tobytes(), rgba.size, "RGBA").convert_alpha()
            else:
                surf = pygame.image.frombuffer(rgb.tobytes(), rgb.size, "RGB").convert()
            if len(self._thumb_cache) > 64:
                self._thumb_cache.clear()
            self._thumb_cache[key] = surf
            return surf
        except Exception:
            return None

    def _load_full_surface(self, path_str: str, box_size: tuple[int, int]) -> pygame.Surface | None:
        p = Path(path_str)
        try:
            key = f"{path_str}:{p.stat().st_mtime_ns}"
        except OSError:
            return None
        if self._full_cache and self._full_cache[0] == key:
            return self._full_cache[1]
        try:
            with Image.open(p) as im:
                rgb = im.convert("RGB")
                rgb.thumbnail(box_size, Image.Resampling.BILINEAR)
                surf = pygame.image.frombuffer(rgb.tobytes(), rgb.size, "RGB").convert()
            self._full_cache = (key, surf)
            return surf
        except Exception:
            return None

    def _draw_veil(
        self, canvas: pygame.Surface, rect: pygame.Rect, amount: float, milky: bool, pal: UiPalette
    ) -> None:
        """Cover a photo with a flat veil: milky white for instant film, the mat colour otherwise."""
        colour = (244, 243, 238) if milky else pal.mat[:3]
        key = (rect.size, colour)
        surf = self._veils.get(key)
        if surf is None:
            if len(self._veils) > 16:
                self._veils.clear()
            surf = pygame.Surface(rect.size)
            surf.fill(colour)
            self._veils[key] = surf
        surf.set_alpha(int(round(255 * min(1.0, amount) ** 1.25 * (0.92 if milky else 1.0))))
        canvas.blit(surf, rect.topleft)

    def _header(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        title: str,
        subtitle: str | None = None,
        *,
        max_w: int = 300,
    ) -> None:
        r = blit_text(canvas, fonts.display, title, pal.fg, midleft=(_M, 28), max_w=max_w)
        if subtitle:
            blit_text(canvas, fonts.body, subtitle, pal.text_muted, midleft=(r.right + 10, 30),
                      max_w=max(0, max_w - r.width - 10))
        draw_hairline(canvas, pal, 0, _W, HEADER_H)

    def _text_button(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        rect: pygame.Rect,
        label: str | None,
        *,
        icon: str | None = None,
        primary: bool = False,
        selected: bool = False,
        disabled: bool = False,
        radius: int | None = None,
        font: pygame.font.Font | None = None,
    ) -> None:
        draw_button(
            canvas, rect, pal, font or fonts.badge, label,
            icon=icon, icon_size=16,
            variant="primary" if primary else "secondary",
            selected=selected, disabled=disabled,
            hover=self._hover(rect, state), radius=radius,
        )

    def _dialog(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        *,
        icon: str,
        title: str,
        body: str,
        cancel: tuple[str, str],
        confirm: tuple[str, str],
    ) -> list[HitBox]:
        draw_scrim(canvas, pal)
        dlg = pygame.Rect(150, 118, 340, 232)
        draw_rrect(canvas, dlg, pal.surface, radius=18, border=pal.border_dim)
        draw_circle(canvas, (dlg.centerx, dlg.y + 46), 22, pal.surface_alt)
        draw_icon(canvas, icon, dlg.centerx, dlg.y + 46, 22, pal.fg)
        blit_text(canvas, fonts.title, title, pal.fg, center=(dlg.centerx, dlg.y + 96), max_w=dlg.width - 40)
        blit_text(canvas, fonts.caption, body, pal.text_sec, center=(dlg.centerx, dlg.y + 124), max_w=dlg.width - 40)
        r_no = pygame.Rect(dlg.x + 20, dlg.bottom - 64, 142, 44)
        r_yes = pygame.Rect(dlg.right - 162, dlg.bottom - 64, 142, 44)
        self._text_button(canvas, fonts, pal, state, r_no, cancel[0], radius=12, font=fonts.body_bold)
        self._text_button(canvas, fonts, pal, state, r_yes, confirm[0], primary=True, radius=12, font=fonts.body_bold)
        return [HitBox(r_no, cancel[1]), HitBox(r_yes, confirm[1])]

    # ------------------------------------------------------------------ render

    def render(
        self,
        canvas: pygame.Surface,
        *,
        state: UiState,
        live_frame: np.ndarray | None,
        histogram: np.ndarray | None,
        stats: SystemStats,
        sync_summary: dict[str, int],
        photos: list[PhotoRecord],
        latest_thumb_path: Path | None,
        now_mono: float,
    ) -> list[HitBox]:
        fonts = self._ensure_fonts()
        pal = get_palette(state.theme_mode)
        hitboxes: list[HitBox] = []

        if state.screen in (
            AppScreen.GALLERY,
            AppScreen.SETTINGS,
            AppScreen.PHONE,
            AppScreen.FULL_MENU,
            AppScreen.QUICK_MENU,
            AppScreen.PRESETS,
            AppScreen.ERROR,
        ):
            canvas.fill(pal.bg)
        else:
            self._blit_live_feed(canvas, live_frame, fonts, pal, state.fatal_error)

        if state.screen == AppScreen.LIVE:
            hitboxes.extend(
                self._render_live_hud(
                    canvas, fonts, pal, state, histogram, stats, sync_summary, latest_thumb_path, now_mono
                )
            )
        elif state.screen == AppScreen.CAPTURING:
            hitboxes.extend(self._render_capturing(canvas, fonts, pal, state, now_mono))
        elif state.screen == AppScreen.QUICK_MENU:
            hitboxes.extend(self._render_quick_menu(canvas, fonts, pal, state))
        elif state.screen == AppScreen.FULL_MENU:
            hitboxes.extend(self._render_full_menu(canvas, fonts, pal, state))
        elif state.screen == AppScreen.PRESETS:
            hitboxes.extend(self._render_presets(canvas, fonts, pal, state))
        elif state.screen == AppScreen.MANUAL:
            hitboxes.extend(self._render_manual(canvas, fonts, pal, state))
        elif state.screen == AppScreen.GALLERY:
            hitboxes.extend(self._render_gallery(canvas, fonts, pal, state, photos, now_mono))
        elif state.screen == AppScreen.SETTINGS:
            hitboxes.extend(self._render_settings(canvas, fonts, pal, state, stats, sync_summary))
        elif state.screen == AppScreen.PHONE:
            hitboxes.extend(self._render_phone(canvas, fonts, pal, state, stats))
        elif state.screen == AppScreen.ERROR:
            hitboxes.extend(self._render_error_screen(canvas, fonts, pal, state))

        toast = state.active_toast()
        if toast and state.screen != AppScreen.ERROR:
            self._render_toast(canvas, fonts, pal, state, toast)

        return hitboxes

    def _render_toast(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState, toast: str) -> None:
        msg = fit_text(fonts.body_bold, toast, 456)
        w = text_width(fonts.body_bold, msg) + 40
        over_camera = state.screen in (AppScreen.LIVE, AppScreen.CAPTURING, AppScreen.MANUAL)
        y = 52 if over_camera else _H - 16 - 36
        r = pygame.Rect(0, y, w, 36)
        r.centerx = _W // 2
        draw_rrect(canvas, r, pal.selected_bg, radius=18)
        blit_text(canvas, fonts.body_bold, msg, pal.selected_fg, center=r.center)

    def _blit_live_feed(
        self,
        canvas: pygame.Surface,
        live_frame: np.ndarray | None,
        fonts: ThemeFonts,
        pal: UiPalette,
        cam_error: str | None,
    ) -> None:
        self._has_frame = live_frame is not None and live_frame.ndim == 3
        if self._has_frame:
            fh, fw = live_frame.shape[:2]
            surf = pygame.image.frombuffer(memoryview(live_frame), (fw, fh), "RGB")
            if (fw, fh) == (_W, _H):
                canvas.blit(surf, (0, 0))
            else:
                # Match canvas 32-bit pixel format before smoothscale to prevent 24-bit stride bugs
                surf_c = surf.convert(canvas)
                pygame.transform.smoothscale(surf_c, (_W, _H), canvas)
            return
        canvas.fill((6, 6, 6) if pal.mode == "dark" else pal.bg)
        msg = cam_error or "Starting camera…"
        draw_icon(canvas, "shutter", _W // 2, 214, 34, pal.text_muted)
        blit_text(canvas, fonts.body, msg, pal.text_sec, center=(_W // 2, 258), max_w=420)

    # ------------------------------------------------------------------ live HUD

    def _chip(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        rect: pygame.Rect,
        label: str | None,
        *,
        icon: str | None = None,
        active: bool = False,
        font: pygame.font.Font | None = None,
    ) -> None:
        """Translucent HUD chip floating over the camera image."""
        if active:
            draw_rrect(canvas, rect, pal.selected_bg, radius=rect.height // 2)
            fg = pal.selected_fg
        else:
            hov = self._hover(rect, state)
            fill = (*pal.surface_hover, 220) if hov else pal.chip_rgba
            draw_rrect(canvas, rect, fill, radius=rect.height // 2, border=(*pal.border_mid, 110))
            fg = pal.fg
        f = font or fonts.badge
        icon_sz = 14
        gap = 6
        lab = fit_text(f, label, rect.width - 20 - (icon_sz + gap if icon else 0)) if label else ""
        total = (icon_sz if icon else 0) + (gap if icon and lab else 0) + (text_width(f, lab) if lab else 0)
        x = rect.centerx - total // 2
        if icon:
            draw_icon(canvas, icon, x + icon_sz // 2, rect.centery, icon_sz, fg)
            x += icon_sz + gap
        if lab:
            s = render_text(f, lab, fg)
            canvas.blit(s, s.get_rect(midleft=(x, rect.centery)))

    def _draw_rgb_histogram(
        self, canvas: pygame.Surface, pal: UiPalette, rect: pygame.Rect, histogram: np.ndarray | None
    ) -> None:
        """RGB histogram in one box, like a camera's: the three channels are added together, so
        where they overlap the fill turns cyan / magenta / yellow and grey-white where all three
        agree. Always on a dark panel (additive colour needs one), in both themes. A channel
        clipping at either end lights a small tick in its colour at that edge."""
        draw_rrect(canvas, rect, (8, 8, 8, 215), radius=R_MD, border=(*pal.border_mid, 110))
        pw, ph = rect.width - 12, rect.height - 12  # plot area
        px, py = rect.x + 6, rect.y + 6
        grid = (34, 34, 34)
        for k in (1, 2, 3):
            gx = px + round(pw * k / 4)
            pygame.draw.line(canvas, grid, (gx, py), (gx, py + ph - 1))
        pygame.draw.line(canvas, (52, 52, 52), (px, py + ph - 1), (px + pw - 1, py + ph - 1))
        if histogram is None:
            return
        # the plot only changes with a new camera frame; reuse it for in-between UI frames
        if self._hist_surf is not None and getattr(self, "_hist_src", None) is histogram:
            canvas.blit(self._hist_surf, (px, py), special_flags=pygame.BLEND_RGB_ADD)
            self._draw_clip_ticks(canvas, rect, py, self._hist_clip)
            return
        hist = np.asarray(histogram, dtype=np.float32)
        if hist.ndim == 1:
            hist = np.stack([hist, hist, hist])
        if hist.shape[-1] < 8:
            return
        # resample each channel to one column per pixel
        xs = np.linspace(0, hist.shape[1] - 1, pw)
        cols = np.stack([np.interp(xs, np.arange(hist.shape[1]), hist[c]) for c in range(3)])
        # gentle gamma so a small channel next to a tall spike stays readable
        heights = np.clip(np.power(np.clip(cols, 0, 1), 0.7) * (ph - 1), 0, ph - 1)  # (3, pw)
        rows = np.arange(ph, dtype=np.float32)[None, None, :]  # 0 = top
        top = (ph - 1) - heights[:, :, None]  # (3, pw, 1)
        fill = (rows >= top) & (heights[:, :, None] >= 0.6)  # no line along the floor where a channel is empty
        edge = fill & (rows < top + 1.5)
        # 120 for the body, 235 for the outline; surfarray order is x, y, rgb
        img = np.ascontiguousarray((fill.astype(np.uint8) * 120 + edge.astype(np.uint8) * 115).transpose(1, 2, 0))
        if self._hist_surf is None or self._hist_surf.get_size() != (pw, ph):
            self._hist_surf = pygame.Surface((pw, ph))
        pygame.surfarray.blit_array(self._hist_surf, img)
        self._hist_src = histogram
        # clipping: an end bin holding a real share of the frame
        self._hist_clip = [(bool(hist[c, 0] > 0.25), bool(hist[c, -1] > 0.25)) for c in range(3)]
        canvas.blit(self._hist_surf, (px, py), special_flags=pygame.BLEND_RGB_ADD)
        self._draw_clip_ticks(canvas, rect, py, self._hist_clip)

    @staticmethod
    def _draw_clip_ticks(canvas: pygame.Surface, rect: pygame.Rect, py: int, clip: list[tuple[bool, bool]]) -> None:
        chan = ((255, 70, 70), (70, 235, 90), (80, 140, 255))
        for c, (low, high) in enumerate(clip):
            if high:
                pygame.draw.line(canvas, chan[c], (rect.right - 3, py + c * 4), (rect.right - 3, py + c * 4 + 2), 2)
            if low:
                pygame.draw.line(canvas, chan[c], (rect.x + 2, py + c * 4), (rect.x + 2, py + c * 4 + 2), 2)

    def _render_live_hud(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        histogram: np.ndarray | None,
        stats: SystemStats,
        sync_summary: dict[str, int],
        latest_thumb_path: Path | None,
        now_mono: float,
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        if now_mono < state.shutter_flash_until:
            canvas.fill((0, 0, 0))
            pygame.draw.rect(canvas, (255, 255, 255), (0, 0, _W, _H), 3)
            return hits

        shade = (0, 0, 0) if pal.mode == "dark" else (255, 255, 255)

        # Framing guides: thin corner brackets + centre mark, drawn directly (no alpha surfaces)
        if self._has_frame:
            gc = (235, 235, 235)
            for cx, cy, dx, dy in ((24, 62, 18, 18), (616, 62, -18, 18), (24, 392, 18, -18), (616, 392, -18, -18)):
                pygame.draw.line(canvas, gc, (cx, cy), (cx + dx, cy), 1)
                pygame.draw.line(canvas, gc, (cx, cy), (cx, cy + dy), 1)
            pygame.draw.line(canvas, gc, (313, 227), (327, 227), 1)
            pygame.draw.line(canvas, gc, (320, 220), (320, 234), 1)

        # ---- top bar
        if pal.mode == "dark":
            draw_vgradient(canvas, pygame.Rect(0, 0, _W, 60), shade, 150, 0)

        preset = self._preset_def(state.look_id)
        r_mode = pygame.Rect(12, 8, 80, 32)
        self._chip(canvas, fonts, pal, state, r_mode, _scene_label(state).upper(), active=state.mode != "auto")
        hits.append(HitBox(r_mode, "open_mode"))

        r_look = pygame.Rect(98, 8, 134, 32)
        self._chip(canvas, fonts, pal, state, r_look, preset.short_label, icon="presets", active=preset.id != "none")
        hits.append(HitBox(r_look, "open_presets"))

        r_zoom = pygame.Rect(238, 8, 50, 32)
        self._chip(canvas, fonts, pal, state, r_zoom, f"{state.zoom:.0f}×", active=state.zoom > 1.01)
        hits.append(HitBox(r_zoom, "cycle_zoom"))

        r_tmr = pygame.Rect(294, 8, 66, 32)
        self._chip(canvas, fonts, pal, state, r_tmr, f"{state.timer_sec}s" if state.timer_sec > 0 else "Off",
                   icon="timer", active=state.timer_sec > 0)
        hits.append(HitBox(r_tmr, "cycle_timer"))

        x0 = 366
        if state.flash_mode != "none":
            if state.flash_status == "cooling" and state.flash_ready_in > 0.05:
                fl_txt = f"{int(state.flash_ready_in) + 1}s"
            else:
                fl_txt = state.flash_mode.capitalize()
            r_fl = pygame.Rect(x0, 8, 66, 32)
            self._chip(canvas, fonts, pal, state, r_fl, fl_txt,
                       icon="flash_off" if state.flash_mode == "off" else "flash",
                       active=state.flash_status == "firing")
            hits.append(HitBox(r_fl, "cycle_flash"))
            x0 += 70

        warn = stats.undervoltage_now or stats.throttled_now or not stats.clock_synced
        right_limit = 516 if warn else 548
        if state.processing_pending > 0:
            r_p = pygame.Rect(x0, 8, min(96, right_limit - x0), 32)
            self._chip(canvas, fonts, pal, state, r_p, f"Saving {state.processing_pending}", active=True)
        elif state.developing_count > 0:
            r_d = pygame.Rect(x0, 8, min(132, right_limit - x0), 32)
            self._chip(canvas, fonts, pal, state, r_d, f"Developing {state.developing_count}", icon="develop")
        elif state.pack_counter_enabled and preset.pack_counter:
            r_pk = pygame.Rect(x0, 8, min(92, right_limit - x0), 32)
            self._chip(canvas, fonts, pal, state, r_pk, f"Pack {state.pack_shots_left}/{state.pack_capacity}", icon="develop")
            hits.append(HitBox(r_pk, "reset_pack"))
        else:
            gb = stats.disk_free_mb / 1024.0
            compact = state.flash_mode != "none"  # the flash chip takes some of the bar
            disk_txt = "Disk low" if stats.disk_low else (f"{gb:.0f} GB" if compact and gb >= 10 else f"{gb:.1f} GB")
            q_pending = sync_summary.get("pending", 0) + sync_summary.get("failed", 0) + sync_summary.get("uploading", 0)
            if state.sync_enabled and state.sync_offline and q_pending > 0:
                sync_txt = f"Offline ↑{q_pending}"
            elif state.sync_enabled:
                sync_txt = f"↑{q_pending}" if q_pending > 0 else "Synced"
            else:
                sync_txt = "Local"
            parts = [disk_txt, sync_txt]
            if stats.cpu_temp_c is not None and not compact:
                parts.append(f"{int(round(stats.cpu_temp_c))}°")
            info = "  ·  ".join(parts)
            w = min(right_limit - x0, text_width(fonts.caption, info) + 24)
            r_info = pygame.Rect(x0, 8, w, 32)
            draw_rrect(canvas, r_info, pal.chip_rgba, radius=16)
            blit_text(canvas, fonts.caption, info, pal.text_sec if pal.mode == "light" else pal.fg,
                      center=r_info.center, max_w=w - 20)

        if warn:
            draw_circle(canvas, (538, 24), 16, pal.selected_bg)
            draw_icon(canvas, "warn", 538, 23, 16, pal.selected_fg)

        r_theme = pygame.Rect(560, 8, 32, 32)
        self._chip(canvas, fonts, pal, state, r_theme, None, icon="sun" if pal.mode == "light" else "moon")
        hits.append(HitBox(r_theme, "toggle_theme"))

        r_set = pygame.Rect(598, 8, 32, 32)
        self._chip(canvas, fonts, pal, state, r_set, None, icon="settings")
        hits.append(HitBox(r_set, "open_settings"))

        # ---- bottom deck
        if pal.mode == "dark":
            draw_vgradient(canvas, pygame.Rect(0, 380, _W, 34), shade, 0, pal.bar_rgba[3])
        draw_alpha_rect(canvas, pygame.Rect(0, 414, _W, 66), pal.bar_rgba)
        if pal.mode == "light":
            draw_hairline(canvas, pal, 0, _W, 414)

        iso_disp = state.iso if state.mode == "manual" else state.live_iso
        shut_disp = format_shutter_us(state.shutter_us if state.mode == "manual" else state.live_shutter_us)
        cols = [
            (pygame.Rect(10, 414, 56, 60), "ISO", str(iso_disp), 1),
            (pygame.Rect(66, 414, 72, 60), "SHUTTER", shut_disp, 0),
            (pygame.Rect(138, 414, 58, 60), "EV", f"{state.ev:+.1f}", 2),
            (pygame.Rect(196, 414, 64, 60), "WB", _wb_label(state).upper()[:5], 3),
        ]
        for rect, lbl, val, dial_idx in cols:
            if self._hover(rect, state):
                draw_rrect(canvas, rect.inflate(-2, -4), (*pal.surface_hover, 200), radius=R_MD)
            blit_text(canvas, fonts.micro, lbl, pal.text_muted if pal.mode == "light" else pal.text_sec,
                      topleft=(rect.x + 8, rect.y + 10), tracking=1)
            blit_text(canvas, fonts.readout, val, pal.fg, topleft=(rect.x + 7, rect.y + 26), max_w=rect.width - 8)
            hits.append(HitBox(rect, "open_manual_dial", dial_idx))

        # Histogram
        h_rect = pygame.Rect(266, 420, 80, 48)
        self._draw_rgb_histogram(canvas, pal, h_rect, histogram)

        # Quick menu & looks buttons (icon + label)
        for rect, icon, lbl, action in (
            (pygame.Rect(354, 420, 48, 48), "sliders", "Quick", "open_quick"),
            (pygame.Rect(408, 420, 48, 48), "presets", "Looks", "open_presets"),
        ):
            hov = self._hover(rect, state)
            draw_rrect(canvas, rect, (*pal.surface_hover, 230) if hov else (*pal.surface, 150),
                       radius=R_LG, border=(*pal.border_mid, 100))
            draw_icon(canvas, icon, rect.centerx, rect.y + 18, 18, pal.fg)
            blit_text(canvas, fonts.micro, lbl, pal.fg, center=(rect.centerx, rect.bottom - 11))
            hits.append(HitBox(rect, action))

        # Gallery: latest thumbnail with rounded corners
        r_gal = pygame.Rect(462, 420, 48, 48)
        thumb = (self._load_thumb_surface(str(latest_thumb_path), (r_gal.width, r_gal.height), cover=True, radius=R_LG)
                 if latest_thumb_path else None)
        if thumb is not None:
            canvas.blit(thumb, r_gal.topleft)
            draw_rrect(canvas, r_gal, None, radius=R_LG, border=(*pal.fg, 210), border_w=2)
        else:
            draw_rrect(canvas, r_gal, (*pal.surface, 150), radius=R_LG, border=(*pal.border_mid, 100))
            draw_icon(canvas, "gallery", r_gal.centerx, r_gal.centery, 22, pal.fg)
        hits.append(HitBox(r_gal, "open_gallery"))

        # Shutter: classic ring + disc
        r_shut = pygame.Rect(540, 410, 100, 70)
        c = (586, 444)
        hov = self._hover(r_shut, state)
        draw_circle(canvas, c, 30, None, pal.fg, 3)
        draw_circle(canvas, c, 21 if hov else 23, pal.fg)
        if state.burst_count > 1:
            b = pygame.Rect(0, 0, 30, 20)
            b.center = (c[0] + 24, c[1] - 24)
            draw_rrect(canvas, b, pal.bg, radius=10, border=pal.fg)
            blit_text(canvas, fonts.micro, f"×{state.burst_count}", pal.fg, center=b.center)
        hits.append(HitBox(r_shut, "shutter"))
        return hits

    # ------------------------------------------------------------------ capturing

    def _render_capturing(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        now_mono: float,
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        if now_mono < state.shutter_flash_until:
            canvas.fill((0, 0, 0))
            pygame.draw.rect(canvas, (255, 255, 255), (0, 0, _W, _H), 3)
            return hits

        if state.countdown_active:
            draw_alpha_rect(canvas, canvas.get_rect(), (0, 0, 0, 90))
            c = (_W // 2, 206)
            draw_circle(canvas, c, 92, pal.scrim_rgba)
            # dotted progress ring (cached dots, no aliased arcs)
            total = max(1, state.timer_sec or state.countdown_remaining or 1)
            rem = max(0.0, state.countdown_end_mono - now_mono)
            frac = max(0.0, min(1.0, rem / float(total)))
            n = 40
            lit = int(round(frac * n))
            import math
            for i in range(n):
                a = -math.pi / 2 + (i / n) * 2 * math.pi
                p = (int(round(c[0] + math.cos(a) * 80)), int(round(c[1] + math.sin(a) * 80)))
                draw_circle(canvas, p, 3 if i < lit else 2, pal.fg if i < lit else pal.border_mid)
            num = render_text(fonts.countdown, str(max(1, state.countdown_remaining)), pal.fg)
            canvas.blit(num, num.get_rect(center=(c[0], c[1] - 6)))
            blit_text(canvas, fonts.micro, "SELF-TIMER", pal.text_sec, center=(c[0], c[1] + 46), tracking=2)
            r_cancel = pygame.Rect(0, 0, 140, 44)
            r_cancel.center = (c[0], 352)
            draw_button(canvas, r_cancel, pal, fonts.body_bold, "Cancel", icon="close",
                        hover=self._hover(r_cancel, state))
            hits.append(HitBox(r_cancel, "cancel_capture"))
        else:
            txt = (f"Capturing  {max(1, state.burst_remaining)} of {state.burst_count}"
                   if state.burst_count > 1 else "Capturing…")
            w = text_width(fonts.body_bold, txt) + 64
            r = pygame.Rect(0, 0, w, 48)
            r.center = (_W // 2, 232)
            draw_rrect(canvas, r, pal.scrim_rgba, radius=24, border=pal.border_dim)
            draw_circle(canvas, (r.x + 24, r.centery), 6, pal.fg)
            blit_text(canvas, fonts.body_bold, txt, pal.fg, midleft=(r.x + 40, r.centery))
        return hits

    # ------------------------------------------------------------------ presets

    def _render_presets(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        cur_preset = self._preset_def(state.look_id)
        self._header(canvas, fonts, pal, "Looks", f"{len(self.cfg.presets.ordered_ids)} presets")

        is_fav = cur_preset.id in state.favorites
        r_fav = pygame.Rect(444, 10, 88, 36)
        self._text_button(canvas, fonts, pal, state, r_fav, "Saved" if is_fav else "Save",
                          icon="star_filled" if is_fav else "star", selected=is_fav)
        hits.append(HitBox(r_fav, "preset_toggle_fav", cur_preset.id))

        r_done = pygame.Rect(540, 10, 84, 36)
        self._text_button(canvas, fonts, pal, state, r_done, "Done", primary=True)
        hits.append(HitBox(r_done, "go_live"))

        # ---- group filter: segmented control
        track = pygame.Rect(_M, 66, _W - 2 * _M, 32)
        draw_rrect(canvas, track, pal.surface, radius=16, border=pal.border_dim)
        labels: list[tuple[str, str]] = []
        for code, title in PRESET_GROUPS:
            labels.append((code, str(len(state.favorites)) if code == "FAV" else title))
        widths = [text_width(fonts.badge, t) + (20 if c == "FAV" else 0) for c, t in labels]
        spare = track.width - 4 - sum(widths)
        pad = spare / len(widths)
        x = float(track.x + 2)
        for (code, title), w in zip(labels, widths):
            seg = pygame.Rect(int(round(x)), track.y + 2, int(round(w + pad)), track.height - 4)
            x += w + pad
            active = state.preset_group == code
            if active:
                draw_rrect(canvas, seg, pal.selected_bg, radius=seg.height // 2)
                fg = pal.selected_fg
            else:
                if self._hover(seg, state):
                    draw_rrect(canvas, seg, pal.surface_hover, radius=seg.height // 2)
                fg = pal.text_sec
            if code == "FAV":
                tw = text_width(fonts.badge, title)
                sx = seg.centerx - (14 + 5 + tw) // 2
                draw_icon(canvas, "star_filled", sx + 7, seg.centery, 13, fg)
                blit_text(canvas, fonts.badge, title, fg, midleft=(sx + 19, seg.centery))
            else:
                blit_text(canvas, fonts.badge, title, fg, center=seg.center)
            hits.append(HitBox(seg, "preset_group", code))

        # ---- cards (4 per page)
        ids = self._filtered_preset_ids(state)
        per_page = 4
        if cur_preset.id in ids and state.preset_scroll >= len(ids):
            state.preset_scroll = (ids.index(cur_preset.id) // per_page) * per_page
        max_scroll = max(0, len(ids) - per_page)
        state.preset_scroll = max(0, min(max_scroll, state.preset_scroll))
        visible = ids[state.preset_scroll : state.preset_scroll + per_page]

        r_prev = pygame.Rect(8, _CARDS_Y, 32, _CARD_H)
        r_next = pygame.Rect(_W - 40, _CARDS_Y, 32, _CARD_H)
        for r, icon, disabled in ((r_prev, "chevron_l", state.preset_scroll == 0),
                                  (r_next, "chevron_r", state.preset_scroll >= max_scroll)):
            btn = pygame.Rect(0, 0, 28, 28)
            btn.center = r.center
            if not disabled:
                draw_circle(canvas, btn.center, 14, pal.surface_hover if self._hover(r, state) else pal.surface, pal.border_dim)
            draw_icon(canvas, icon, btn.centerx, btn.centery, 14, pal.border_mid if disabled else pal.fg)
        hits.append(HitBox(r_prev, "preset_page", -per_page))
        hits.append(HitBox(r_next, "preset_page", per_page))

        for i, pid in enumerate(visible):
            card = pygame.Rect(_CARDS_X0 + i * (_CARD_W + _CARD_GAP), _CARDS_Y, _CARD_W, _CARD_H)
            self._draw_preset_card(canvas, fonts, pal, state, card, pid)
            hits.append(HitBox(card, "preset_select", pid))

        # ---- selected look info
        iy = 276
        nr = blit_text(canvas, fonts.title, cur_preset.label, pal.fg, midleft=(_M, iy), max_w=250)
        tags: list[str] = ["3D LUT" if cur_preset.lut is not None else "PROCEDURAL"]
        if cur_preset.frame.style != "none":
            tags.append(cur_preset.frame.style.replace("_", " ").upper())
        if cur_preset.stamp.type == "led_7seg":
            tags.append("LED DATE")
        if cur_preset.grain.mono:
            tags.append("MONO")
        tx = nr.right + 12
        page_txt = f"{state.preset_scroll + 1}–{min(len(ids), state.preset_scroll + per_page)} of {len(ids)}"
        page_r = blit_text(canvas, fonts.readout_sm, page_txt, pal.text_muted, midright=(_W - _M, iy))
        for tag in tags:
            tw = text_width(fonts.micro, tag, 1) + 14
            if tx + tw > page_r.x - 12:
                break
            tr = pygame.Rect(tx, iy - 10, tw, 20)
            draw_rrect(canvas, tr, None, radius=R_SM, border=pal.border_mid)
            blit_text(canvas, fonts.micro, tag, pal.text_sec, center=tr.center, tracking=1)
            tx += tw + 6
        blit_text(canvas, fonts.caption, cur_preset.description, pal.text_sec, midleft=(_M, iy + 23),
                  max_w=_W - 2 * _M)

        # ---- parameter dock
        dock = pygame.Rect(_M, 320, _W - 2 * _M, 148)
        draw_rrect(canvas, dock, pal.surface, radius=R_LG, border=pal.border_dim)
        sy = dock.y + 30
        blit_text(canvas, fonts.body_bold, "Strength", pal.fg, midleft=(dock.x + 16, sy))
        pct = f"{int(round(state.look_strength * 100))}%"
        blit_text(canvas, fonts.readout, pct, pal.fg, midright=(dock.right - 16, sy))
        slider_r = pygame.Rect(dock.x + 112, sy - 14, 400, 28)
        draw_slider_bar(canvas, slider_r, state.look_strength, pal)
        hits.append(HitBox(slider_r, "preset_strength_slider", slider_r))
        draw_hairline(canvas, pal, dock.x + 1, dock.right - 1, dock.y + 60)
        pygame.draw.line(canvas, pal.border_dim, (dock.centerx, dock.y + 61), (dock.centerx, dock.bottom - 2), 1)

        cells = (
            (pygame.Rect(dock.x, dock.y + 61, dock.width // 2, dock.height - 61), "Film frame",
             "Instant & film borders", state.frames_enabled, "toggle_frames"),
            (pygame.Rect(dock.centerx + 1, dock.y + 61, dock.width // 2 - 1, dock.height - 61), "Film artifacts",
             "Grain · leaks · chemistry", state.artifacts_enabled, "toggle_artifacts"),
        )
        for rect, title, sub, on, action in cells:
            if self._hover(rect, state):
                draw_rrect(canvas, rect.inflate(-8, -8), pal.surface_hover, radius=R_MD)
            blit_text(canvas, fonts.body_bold, title, pal.fg, midleft=(rect.x + 16, rect.centery - 9))
            blit_text(canvas, fonts.caption, sub, pal.text_muted, midleft=(rect.x + 16, rect.centery + 11),
                      max_w=rect.width - 90)
            draw_toggle_switch(canvas, pygame.Rect(rect.right - 60, rect.centery - 12, 44, 24), on, pal)
            hits.append(HitBox(rect, action))
        return hits

    def _draw_preset_card(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        card: pygame.Rect,
        pid: str,
    ) -> None:
        pdef = self._preset_def(pid)
        is_sel = pid == state.look_id
        if is_sel:
            bg, fg, sub = pal.selected_bg, pal.selected_fg, (pal.text_muted if pal.mode == "dark" else (170, 170, 170))
            draw_rrect(canvas, card, bg, radius=R_LG)
        else:
            hov = self._hover(card, state)
            bg = pal.surface_hover if hov else pal.surface
            fg, sub = pal.fg, pal.text_muted
            draw_rrect(canvas, card, bg, radius=R_LG, border=pal.border_mid if hov else pal.border_dim)

        thumb_r = pygame.Rect(card.x + 6, card.y + 6, _THUMB[0], _THUMB[1])
        canvas.blit(self._get_preset_thumb_surface(pid), thumb_r.topleft)
        canvas.blit(corner_mask(thumb_r.width, thumb_r.height, R_MD, bg), thumb_r.topleft)

        if is_sel:
            draw_circle(canvas, (thumb_r.x + 15, thumb_r.y + 15), 10, pal.selected_bg)
            draw_icon(canvas, "check", thumb_r.x + 15, thumb_r.y + 15, 12, pal.selected_fg)
        if pid in state.favorites:
            draw_circle(canvas, (thumb_r.right - 15, thumb_r.y + 15), 10, (0, 0, 0, 150))
            draw_icon(canvas, "star_filled", thumb_r.right - 15, thumb_r.y + 14, 11, (255, 255, 255))

        name_w = card.width - 20
        font = fonts.card_title if text_width(fonts.card_title, pdef.label) <= name_w else fonts.card_title_sm
        blit_text(canvas, font, pdef.label, fg, midleft=(card.x + 10, card.y + 112), max_w=name_w)
        group = _GROUP_NAMES.get(pdef.group_code or "", pdef.group_code or "") if pdef.id != "none" else "No filter"
        meta = group + ("  ·  Frame" if pdef.frame.style != "none" else "")
        if pdef.grain.mono and pdef.group_code != "B":
            meta += "  ·  Mono"
        blit_text(canvas, fonts.caption, meta, sub, midleft=(card.x + 10, card.y + 131), max_w=name_w)

    # ------------------------------------------------------------------ quick menu

    def _render_quick_menu(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        self._header(canvas, fonts, pal, "Quick settings")
        r_done = pygame.Rect(_W - _M - 84, 10, 84, 36)
        self._text_button(canvas, fonts, pal, state, r_done, "Done", primary=True)
        hits.append(HitBox(r_done, "go_live"))

        cur_p = self._preset_def(state.look_id)
        tiles = [
            ("MODE", _scene_label(state), "shutter", "quick_tile", 0, False),
            ("LOOK", cur_p.label, "presets", "open_presets", 1, True),
            ("STRENGTH", f"{int(round(state.look_strength * 100))}%", "sliders", "quick_tile", 2, False),
            ("SELF-TIMER", f"{state.timer_sec}s" if state.timer_sec else "Off", "timer", "quick_tile", 3, False),
            ("BURST", f"{state.burst_count} shots" if state.burst_count > 1 else "Single", "burst", "quick_tile", 4, False),
            ("ZOOM", f"{state.zoom:.0f}×", "zoom", "quick_tile", 5, False),
            ("WHITE BALANCE", _wb_label(state), "sun", "quick_tile", 6, False),
            ("MORE", "All settings", "menu", "open_full_menu", 7, True),
        ]
        gap = 12
        x0, y0 = _M, HEADER_H + 12
        tw = (_W - 2 * _M - 3 * gap) // 4
        th = (_H - _M - y0 - gap) // 2
        for idx, (title, val, icon, action, payload, nav) in enumerate(tiles):
            rect = pygame.Rect(x0 + (idx % 4) * (tw + gap), y0 + (idx // 4) * (th + gap), tw, th)
            is_sel = state.quick_focus == idx
            fg = draw_panel(canvas, rect, palette=pal, state=self._btn_state(rect, state, selected=is_sel), radius=R_LG)
            sub = (pal.text_muted if pal.mode == "dark" else (170, 170, 170)) if is_sel else pal.text_muted
            draw_icon(canvas, icon, rect.x + 26, rect.y + 28, 20, fg)
            if nav:
                draw_icon(canvas, "chevron_r", rect.right - 20, rect.y + 28, 14, sub)
            avail = rect.width - 28
            if text_width(fonts.value, val) <= avail:
                blit_text(canvas, fonts.value, val, fg, topleft=(rect.x + 15, rect.bottom - 44))
                title_y = rect.bottom - 62
            else:
                # long values (e.g. look names) wrap onto two smaller lines
                words, first = val.split(), ""
                while words and text_width(fonts.subtitle, f"{first} {words[0]}".strip()) <= avail:
                    first = f"{first} {words.pop(0)}".strip()
                if not first and words:
                    first = words.pop(0)
                rest = " ".join(words)
                ly = rect.bottom - 42 - (20 if rest else 0)
                blit_text(canvas, fonts.subtitle, first, fg, topleft=(rect.x + 15, ly), max_w=avail)
                if rest:
                    blit_text(canvas, fonts.subtitle, rest, fg, topleft=(rect.x + 15, ly + 20), max_w=avail)
                title_y = ly - 18
            blit_text(canvas, fonts.micro, title, sub, topleft=(rect.x + 16, title_y), tracking=1, max_w=rect.width - 24)
            hits.append(HitBox(rect, action, payload))
        return hits

    # ------------------------------------------------------------------ full menu

    def _render_full_menu(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        self._header(canvas, fonts, pal, "Menu")
        r_back = pygame.Rect(_W - _M - 88, 10, 88, 36)
        self._text_button(canvas, fonts, pal, state, r_back, "Back", icon="chevron_l")
        hits.append(HitBox(r_back, "go_live"))

        tabs = (("Shoot", "shutter"), ("Exposure", "sliders"), ("Looks", "presets"), ("System", "settings"))
        for i, (name, icon) in enumerate(tabs):
            tr = pygame.Rect(_M, 72 + i * 52, 140, 44)
            fg = draw_panel(canvas, tr, palette=pal, state=self._btn_state(tr, state, selected=(state.menu_tab == i)),
                            radius=R_MD, border_width=0 if state.menu_tab != i else 1)
            draw_icon(canvas, icon, tr.x + 22, tr.centery, 16, fg)
            blit_text(canvas, fonts.body_bold, name, fg, midleft=(tr.x + 40, tr.centery))
            hits.append(HitBox(tr, "menu_tab", i))

        pygame.draw.line(canvas, pal.border_dim, (168, 72), (168, 452), 1)

        rows = self._menu_rows_for_tab(state, pal)
        for idx, (row_key, label, val_str) in enumerate(rows[:6]):
            rr = pygame.Rect(180, 72 + idx * 60, _W - _M - 180, 52)
            is_sel = state.menu_row == idx
            draw_rrect(canvas, rr, pal.surface, radius=R_MD, border=pal.fg if is_sel else pal.border_dim,
                       border_w=1)
            if is_sel:
                draw_rrect(canvas, pygame.Rect(rr.x + 6, rr.y + 14, 3, rr.height - 28), pal.fg, radius=1)
            blit_text(canvas, fonts.body_bold, label, pal.fg, midleft=(rr.x + 18, rr.centery), max_w=170)
            if row_key == "open_settings":
                r_go = pygame.Rect(rr.right - 132, rr.y + 8, 124, 36)
                self._text_button(canvas, fonts, pal, state, r_go, "Open", icon="chevron_r", radius=R_MD)
                hits.append(HitBox(r_go, "menu_adj", (row_key, 1, idx)))
                hits.append(HitBox(pygame.Rect(rr.x, rr.y, rr.width - 136, rr.height), "menu_select", idx))
                continue
            r_inc = pygame.Rect(rr.right - 44, rr.y + 8, 36, 36)
            r_dec = pygame.Rect(rr.right - 44 - 116, rr.y + 8, 36, 36)
            for r, icon in ((r_dec, "chevron_l"), (r_inc, "chevron_r")):
                hov = self._hover(r, state)
                draw_rrect(canvas, r, pal.surface_hover if hov else pal.surface_alt, radius=R_MD)
                draw_icon(canvas, icon, r.centerx, r.centery, 14, pal.fg)
            blit_text(canvas, fonts.readout, val_str, pal.fg,
                      center=((r_dec.right + r_inc.left) // 2, rr.centery + 1), max_w=r_inc.left - r_dec.right - 8)
            hits.append(HitBox(r_dec, "menu_adj", (row_key, -1, idx)))
            hits.append(HitBox(r_inc, "menu_adj", (row_key, 1, idx)))
            hits.append(HitBox(pygame.Rect(rr.x, rr.y, r_dec.x - rr.x - 4, rr.height), "menu_select", idx))
        return hits

    def _menu_rows_for_tab(self, state: UiState, pal: UiPalette) -> list[tuple[str, str, str]]:
        if state.menu_tab == 0:
            return [
                ("mode_scene", "Shoot mode", _scene_label(state).upper()),
                ("timer", "Self-timer", f"{state.timer_sec}s" if state.timer_sec else "OFF"),
                ("burst", "Burst count", f"{state.burst_count}"),
                ("zoom", "Digital zoom", f"{state.zoom:.0f}×"),
                ("image_size", "Image size", state.image_size.upper()),
                ("save_dng", "Save RAW (DNG)", _on_off(state.save_dng).upper()),
            ]
        if state.menu_tab == 1:
            return [
                ("shutter", "Shutter", format_shutter_us(state.shutter_us)),
                ("iso", "ISO", str(state.iso)),
                ("ev", "Exposure comp.", f"{state.ev:+.1f}"),
                ("wb", "White balance", _wb_label(state).upper()),
                ("metering", "Metering", METERING_LABELS.get(state.metering_mode, "CTR")),
                ("sharpen", "Mild sharpen", _on_off(state.mild_sharpen).upper()),
            ]
        if state.menu_tab == 2:
            cur_p = self._preset_def(state.look_id)
            return [
                ("look", "Active look", cur_p.short_label),
                ("look_strength", "Strength", f"{int(round(state.look_strength * 100))}%"),
                ("polaroid_frame", "Film frames", _on_off(state.frames_enabled).upper()),
                ("artifacts", "Film artifacts", _on_off(state.artifacts_enabled).upper()),
                ("live_preview", "Live preview", _on_off(state.live_look_preview).upper()),
                ("date_stamp", "Date stamp", _on_off(state.date_stamp).upper()),
            ]
        return [
            ("theme", "Theme", pal.mode.upper()),
            ("rotation", "Sensor flip", f"{state.rotation_deg}°"),
            ("calibration", "Flat-field cal.", _on_off(state.calibration_enabled).upper()),
            ("sync", "Cloud sync", _on_off(state.sync_enabled).upper()),
        ] + ([("flash", "Flash", state.flash_mode.upper())] if state.flash_mode != "none" else []) + [
            ("open_settings", "All settings", "OPEN"),
        ]

    # ------------------------------------------------------------------ manual

    def _render_manual(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        shade = (0, 0, 0) if pal.mode == "dark" else (255, 255, 255)
        if pal.mode == "dark":
            draw_vgradient(canvas, pygame.Rect(0, 262, _W, 36), shade, 0, pal.scrim_rgba[3])
        draw_alpha_rect(canvas, pygame.Rect(0, 298, _W, _H - 298), pal.scrim_rgba)
        draw_hairline(canvas, pal, 0, _W, 298)

        blit_text(canvas, fonts.micro, "MANUAL EXPOSURE", pal.fg, midleft=(_M, 318), tracking=2)
        blit_text(canvas, fonts.caption, "Scroll or tap − / + to adjust", pal.text_muted, midleft=(_M, 336))

        r_auto = pygame.Rect(368, 304, 76, 36)
        self._text_button(canvas, fonts, pal, state, r_auto, "Auto")
        hits.append(HitBox(r_auto, "set_auto"))
        r_shot = pygame.Rect(450, 304, 84, 36)
        self._text_button(canvas, fonts, pal, state, r_shot, "Shoot", icon="shutter", primary=True)
        hits.append(HitBox(r_shot, "shutter"))
        r_done = pygame.Rect(540, 304, 84, 36)
        self._text_button(canvas, fonts, pal, state, r_done, "Done")
        hits.append(HitBox(r_done, "go_live"))

        dials = [
            ("SHUTTER", format_shutter_us(state.shutter_us)),
            ("ISO", str(state.iso)),
            ("EV", f"{state.ev:+.1f}"),
            ("WB", _wb_label(state).upper()),
            ("METER", METERING_LABELS.get(state.metering_mode, "CTR")),
        ]
        gap = 8
        dw = (_W - 2 * _M - 4 * gap) // 5
        for idx, (name, val) in enumerate(dials):
            dr = pygame.Rect(_M + idx * (dw + gap), 352, dw, 116)
            is_sel = state.manual_dial == idx
            fg = draw_panel(canvas, dr, palette=pal, state=self._btn_state(dr, state, selected=is_sel), radius=R_LG)
            sub = (170, 170, 170) if (is_sel and pal.mode == "light") else pal.text_muted
            blit_text(canvas, fonts.micro, name, sub, topleft=(dr.x + 12, dr.y + 12), tracking=1)
            vf = fonts.readout_lg if text_width(fonts.readout_lg, val) <= dr.width - 20 else fonts.readout
            blit_text(canvas, vf, val, fg, midleft=(dr.x + 11, dr.y + 46), max_w=dr.width - 18)

            r_m = pygame.Rect(dr.x + 8, dr.bottom - 44, (dr.width - 24) // 2, 36)
            r_p = pygame.Rect(dr.right - 8 - r_m.width, dr.bottom - 44, r_m.width, 36)
            for r, icon in ((r_m, "minus"), (r_p, "plus")):
                if is_sel:
                    draw_rrect(canvas, r, None, radius=R_MD, border=pal.border_mid)
                    ic = pal.selected_fg
                else:
                    draw_rrect(canvas, r, pal.surface_hover if self._hover(r, state) else pal.surface_alt, radius=R_MD)
                    ic = pal.fg
                draw_icon(canvas, icon, r.centerx, r.centery, 14, ic)
            hits.append(HitBox(r_m, "manual_adj", (idx, -1)))
            hits.append(HitBox(r_p, "manual_adj", (idx, 1)))
            hits.append(HitBox(pygame.Rect(dr.x, dr.y, dr.width, dr.height - 48), "manual_select", idx))
        return hits

    # ------------------------------------------------------------------ gallery

    def _render_gallery(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        photos: list[PhotoRecord],
        now_mono: float,
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        r_back = pygame.Rect(_W - _M - 88, 10, 88, 36)

        if not photos:
            self._header(canvas, fonts, pal, "Gallery", "0 photos")
            self._text_button(canvas, fonts, pal, state, r_back, "Back", icon="chevron_l")
            hits.append(HitBox(r_back, "gallery_back"))
            draw_circle(canvas, (_W // 2, 218), 36, pal.surface, pal.border_dim)
            draw_icon(canvas, "gallery", _W // 2, 218, 30, pal.text_sec)
            blit_text(canvas, fonts.subtitle, "No photos yet", pal.fg, center=(_W // 2, 280))
            blit_text(canvas, fonts.caption, "Photos you take will appear here.", pal.text_muted, center=(_W // 2, 304))
            if state.phone_available:
                r_phone = pygame.Rect(r_back.x - 12 - 36, 10, 36, 36)
                draw_button(canvas, r_phone, pal, icon="phone", icon_size=18, hover=self._hover(r_phone, state))
                hits.append(HitBox(r_phone, "open_phone"))
            return hits

        if state.gallery_fullscreen:
            return self._render_gallery_full(canvas, fonts, pal, state, photos, now_mono, r_back)

        per_page = 6
        total_pages = max(1, (len(photos) + per_page - 1) // per_page)
        page = max(0, min(total_pages - 1, state.gallery_page))
        state.gallery_page = page

        n = len(photos)
        self._header(canvas, fonts, pal, "Gallery", f"{n} photo{'s' if n != 1 else ''}", max_w=320)
        self._text_button(canvas, fonts, pal, state, r_back, "Back", icon="chevron_l")
        hits.append(HitBox(r_back, "gallery_back"))

        r_next = pygame.Rect(r_back.x - 12 - 36, 10, 36, 36)
        r_prev = pygame.Rect(r_next.x - 64 - 36, 10, 36, 36)
        for r, icon, dis in ((r_prev, "chevron_l", page == 0), (r_next, "chevron_r", page >= total_pages - 1)):
            draw_button(canvas, r, pal, icon=icon, icon_size=14, disabled=dis, hover=self._hover(r, state))
        blit_text(canvas, fonts.readout_sm, f"{page + 1} / {total_pages}", pal.text_sec,
                  center=((r_prev.right + r_next.left) // 2, 28))
        hits.append(HitBox(r_prev, "gallery_page", -1))
        hits.append(HitBox(r_next, "gallery_page", 1))
        if state.phone_available:
            r_phone = pygame.Rect(r_prev.x - 12 - 36, 10, 36, 36)
            draw_button(canvas, r_phone, pal, icon="phone", icon_size=18, hover=self._hover(r_phone, state))
            hits.append(HitBox(r_phone, "open_phone"))

        gap = 12
        cw = (_W - 2 * _M - 2 * gap) // 3
        ch = 196
        start = page * per_page
        for i, rec in enumerate(photos[start : start + per_page]):
            abs_idx = start + i
            card = pygame.Rect(_M + (i % 3) * (cw + gap), 68 + (i // 3) * (ch + gap), cw, ch)
            is_sel = state.gallery_index == abs_idx
            hov = self._hover(card, state)
            draw_rrect(canvas, card, pal.surface_hover if hov else pal.surface, radius=R_LG,
                       border=pal.fg if is_sel else pal.border_dim, border_w=2 if is_sel else 1)
            mat = pygame.Rect(card.x + 6, card.y + 6, card.width - 12, 136)
            draw_rrect(canvas, mat, pal.mat, radius=R_MD)
            ts = self._load_thumb_surface(rec.thumb_path, (mat.width - 12, mat.height - 12))
            pdef = self._preset_def(rec.look_id)
            veil, badge = develop_veil(rec, state, pdef.developing_anim, now_mono)
            if ts is not None:
                tr = ts.get_rect(center=mat.center)
                canvas.blit(ts, tr)
                if veil > 0.0:
                    self._draw_veil(canvas, tr, veil, pdef.developing_anim, pal)
            day, tm = _fmt_captured(rec)
            blit_text(canvas, fonts.card_title, f"{day}  {tm}".strip(), pal.fg, midleft=(card.x + 12, card.y + 158),
                      max_w=card.width - 24)
            status = "Developing…" if rec.render_state == "pending" else rec.sync_status.title()
            meta = f"{pdef.label}  ·  {status}"
            blit_text(canvas, fonts.caption, meta, pal.text_muted, midleft=(card.x + 12, card.y + 177),
                      max_w=card.width - 24)
            hits.append(HitBox(card, "gallery_open_idx", abs_idx))
        return hits

    def _render_gallery_full(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        photos: list[PhotoRecord],
        now_mono: float,
        r_back: pygame.Rect,
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        idx = max(0, min(len(photos) - 1, state.gallery_index))
        rec = photos[idx]
        pdef = self._preset_def(rec.look_id)
        day, tm = _fmt_captured(rec)
        self._header(canvas, fonts, pal, f"{day}  {tm}".strip(), f"{idx + 1} of {len(photos)}", max_w=440)
        self._text_button(canvas, fonts, pal, state, r_back, "Back", icon="chevron_l")
        hits.append(HitBox(r_back, "gallery_back"))

        frame_rect = pygame.Rect(_M, 64, _W - 2 * _M, 348)
        draw_rrect(canvas, frame_rect, pal.mat, radius=R_LG)
        full_surf = self._load_full_surface(rec.abs_path, (frame_rect.width - 16, frame_rect.height - 16))
        img_rect = frame_rect
        if full_surf is not None:
            img_rect = full_surf.get_rect(center=frame_rect.center)
            canvas.blit(full_surf, img_rect)

        # "Developing" veil: fresh photos fade in once their Look has rendered;
        # instant presets use the slower milky reveal (also replayable with Develop)
        veil, badge_txt = develop_veil(rec, state, pdef.developing_anim, now_mono)
        if pdef.developing_anim and now_mono < state.developing_until_mono:
            rem = state.developing_until_mono - now_mono
            veil = max(veil, min(1.0, rem / max(0.5, state.developing_duration_sec)))
            badge_txt = f"Developing  {rem:.1f}s"
        if veil > 0.0:
            self._draw_veil(canvas, img_rect, veil, pdef.developing_anim, pal)
        if badge_txt:
            badge = pygame.Rect(0, 0, 176, 30)
            badge.midtop = (frame_rect.centerx, frame_rect.y + 12)
            draw_rrect(canvas, badge, pal.selected_bg, radius=15)
            blit_text(canvas, fonts.badge, badge_txt, pal.selected_fg, center=badge.center)

        if state.gallery_show_info:
            info_r = pygame.Rect(frame_rect.x + 6, frame_rect.bottom - 108, frame_rect.width - 12, 102)
            draw_rrect(canvas, info_r, pal.surface, radius=R_LG, border=pal.border_dim)
            cells = [
                ("FILE", rec.filename),
                ("LOOK", pdef.label),
                ("MODE", rec.scene_mode.title()),
                ("SIZE", f"{rec.width}×{rec.height}  ·  {rec.size_bytes // 1024} KB"),
                ("ISO", str(rec.iso)),
                ("SHUTTER", format_shutter_us(rec.shutter_us)),
                ("SYNC", rec.sync_status.title()),
                ("SEED", str(rec.render_seed)),
            ]
            col_w = [196, 140, 100, 132]
            for ci, (k, v) in enumerate(cells):
                col, row = ci % 4, ci // 4
                cx = info_r.x + 16 + sum(col_w[:col])
                cy = info_r.y + 14 + row * 44
                blit_text(canvas, fonts.micro, k, pal.text_muted, topleft=(cx, cy), tracking=1)
                blit_text(canvas, fonts.caption, v, pal.fg, topleft=(cx, cy + 15), max_w=col_w[col] - 12)

        btns: list[tuple[str, str, str, object]] = [
            ("Prev", "chevron_l", "gallery_step", -1),
            ("Next", "chevron_r", "gallery_step", 1),
            ("Info", "info", "gallery_toggle_info", None),
        ]
        if pdef.developing_anim:
            btns.append(("Develop", "develop", "gallery_replay_dev", None))
        btns += [("Delete", "trash", "gallery_ask_delete", None), ("Grid", "grid", "gallery_grid", None)]
        gap = 8
        bw = (_W - 2 * _M - gap * (len(btns) - 1)) // len(btns)
        for i, (lbl, icon, act, pay) in enumerate(btns):
            rect = pygame.Rect(_M + i * (bw + gap), 422, bw, 44)
            sel = act == "gallery_toggle_info" and state.gallery_show_info
            self._text_button(canvas, fonts, pal, state, rect, lbl, icon=icon, selected=sel, radius=12)
            hits.append(HitBox(rect, act, pay))

        if state.gallery_confirm_delete:
            hits = self._dialog(
                canvas, fonts, pal, state,
                icon="trash", title="Delete this photo?",
                body="The photo and its files are removed from the card.",
                cancel=("Cancel", "gallery_cancel_delete"),
                confirm=("Delete", "gallery_confirm_delete"),
            )
        return hits

    # ------------------------------------------------------------------ settings

    def _render_settings(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        stats: SystemStats,
        sync_summary: dict[str, int],
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        self._header(canvas, fonts, pal, "Settings")
        r_back = pygame.Rect(_W - _M - 88, 10, 88, 36)
        self._text_button(canvas, fonts, pal, state, r_back, "Back", icon="chevron_l")
        hits.append(HitBox(r_back, "go_live"))

        wifi_lbl = (stats.wifi_ssid or "Connected") if stats.wifi_connected else "Offline"
        disk_lbl = f"{stats.disk_free_mb / 1024.0:.1f} GB free"
        cur_p = self._preset_def(state.look_id)

        # (key, label, value_text_or_bool, navigable)
        items: list[tuple[str, str, str | bool, bool]] = [
            ("theme", "Appearance", f"{pal.mode.title()}", True),
            ("date_stamp", "Date / caption stamp", state.date_stamp, False),
            ("frames", "Film & card frames", state.frames_enabled, False),
            ("artifacts", "Grain, leaks & chemistry", state.artifacts_enabled, False),
            ("pack_counter", "Instant pack counter", state.pack_counter_enabled, False),
            ("image_size", "Image resolution", state.image_size.upper(), True),
            ("save_dng", "Save RAW (DNG)", state.save_dng, False),
            ("save_orig", "Save unfiltered original", state.save_original, False),
            ("look", "Active look", cur_p.label, True),
            ("rotation", "Sensor orientation", f"{state.rotation_deg}°", True),
            ("calibration", "Flat-field calibration", state.calibration_enabled, False),
            ("sync", "Google Drive sync", state.sync_enabled, False),
            ("wifi_info", "Wi-Fi", wifi_lbl, False),
            ("phone", "Phone gallery",
             (f"{state.phone_clients} connected" if state.phone_clients else "Scan QR code") if state.phone_available else "Off",
             True),
            ("storage_info", "Storage", disk_lbl, False),
            ("restart", "Restart camera", "", True),
            ("shutdown", "Safe power off", "", True),
            ("about", "About", f"RetroCam v{self.cfg.app.version}  ·  Pi 3B+", False),
        ]

        per_page = 7
        max_scroll = max(0, len(items) - per_page)
        state.settings_scroll = max(0, min(max_scroll, state.settings_scroll))

        r_dn = pygame.Rect(r_back.x - 12 - 36, 10, 36, 36)
        r_up = pygame.Rect(r_dn.x - 8 - 36, 10, 36, 36)
        draw_button(canvas, r_up, pal, icon="chevron_u", icon_size=14, disabled=state.settings_scroll == 0,
                    hover=self._hover(r_up, state))
        draw_button(canvas, r_dn, pal, icon="chevron_d", icon_size=14, disabled=state.settings_scroll >= max_scroll,
                    hover=self._hover(r_dn, state))
        hits.append(HitBox(r_up, "settings_scroll", -2))
        hits.append(HitBox(r_dn, "settings_scroll", 2))

        row_h = 56
        group = pygame.Rect(_M, 68, _W - 2 * _M - 10, row_h * per_page)
        draw_rrect(canvas, group, pal.surface, radius=R_LG, border=pal.border_dim)

        # scroll indicator
        track = pygame.Rect(_W - _M - 3, group.y + 6, 3, group.height - 12)
        draw_rrect(canvas, track, pal.border_dim, radius=1)
        th = max(24, int(track.height * per_page / len(items)))
        ty = track.y + int((track.height - th) * (state.settings_scroll / max(1, max_scroll)))
        draw_rrect(canvas, pygame.Rect(track.x, ty, 3, th), pal.text_sec, radius=1)

        for row_i, (key, label, val, nav) in enumerate(items[state.settings_scroll : state.settings_scroll + per_page]):
            abs_i = state.settings_scroll + row_i
            rr = pygame.Rect(group.x, group.y + row_i * row_h, group.width, row_h)
            if row_i > 0:
                draw_hairline(canvas, pal, rr.x + 16, rr.right - 16, rr.y)
            hl = (state.settings_row == abs_i and not isinstance(val, bool)) or self._hover(rr, state)
            if hl:
                draw_rrect(canvas, rr.inflate(-8, -8), pal.surface_alt if not self._hover(rr, state) else pal.surface_hover,
                           radius=R_MD)
            lab_col = pal.fg
            blit_text(canvas, fonts.body_bold, label, lab_col, midleft=(rr.x + 18, rr.centery), max_w=290)
            right = rr.right - 18
            if isinstance(val, bool):
                draw_toggle_switch(canvas, pygame.Rect(right - 44, rr.centery - 12, 44, 24), val, pal)
            else:
                if nav:
                    draw_icon(canvas, "chevron_r", right - 6, rr.centery, 14, pal.text_muted)
                    right -= 22
                if key == "shutdown":
                    draw_icon(canvas, "power", right - 8, rr.centery, 16, pal.text_sec)
                elif key == "restart":
                    draw_icon(canvas, "restart", right - 8, rr.centery, 16, pal.text_sec)
                if val:
                    blit_text(canvas, fonts.body, str(val), pal.text_sec, midright=(right, rr.centery), max_w=250)
            hits.append(HitBox(rr, "settings_activate", (key, abs_i)))

        if state.confirm_shutdown and state.power_action == "restart":
            hits = self._dialog(
                canvas, fonts, pal, state,
                icon="restart", title="Restart RetroCam?",
                body="Photos are saved first. Back in about 40 s.",
                cancel=("Cancel", "shutdown_cancel"),
                confirm=("Restart", "shutdown_confirm"),
            )
        elif state.confirm_shutdown:
            hits = self._dialog(
                canvas, fonts, pal, state,
                icon="power", title="Power off RetroCam?",
                body="Photos and the sync queue are saved first.",
                cancel=("Cancel", "shutdown_cancel"),
                confirm=("Power off", "shutdown_confirm"),
            )
        return hits

    # ------------------------------------------------------------------ phone gallery

    def _qr_surface(self, url: str, box: int, pal: UiPalette) -> pygame.Surface:
        key = (url, box)
        cached = getattr(self, "_qr_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        m = qr_encode(url)
        n = len(m) + 6  # 3-module quiet zone each side inside the white card
        px = max(2, box // n)
        side = px * n
        surf = pygame.Surface((side, side))
        surf.fill((255, 255, 255))
        ink = (12, 12, 12)
        for y, row in enumerate(m):
            for x, dark in enumerate(row):
                if dark:
                    surf.fill(ink, pygame.Rect((x + 3) * px, (y + 3) * px, px, px))
        self._qr_cache = (key, surf)
        return surf

    def _render_phone(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        pal: UiPalette,
        state: UiState,
        stats: SystemStats,
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        self._header(canvas, fonts, pal, "Phone gallery", "Scan to open on your phone", max_w=360)
        r_back = pygame.Rect(_W - _M - 88, 10, 88, 36)
        self._text_button(canvas, fonts, pal, state, r_back, "Back", icon="chevron_l")
        hits.append(HitBox(r_back, "phone_back"))

        online = state.phone_available and bool(state.phone_url) and not state.phone_ip.startswith("127.")
        card = pygame.Rect(_M, 64, 300, 300)
        if online:
            draw_rrect(canvas, card, (255, 255, 255), radius=R_LG,
                       border=pal.border_mid if pal.mode == "light" else None)
            qr = self._qr_surface(state.phone_url, card.width - 8, pal)
            canvas.blit(qr, qr.get_rect(center=card.center))
            host = state.phone_url.split("//", 1)[-1].split("/", 1)[0]
            blit_text(canvas, fonts.readout, host, pal.fg, center=(card.centerx, card.bottom + 26), max_w=card.width)
            blit_text(canvas, fonts.caption, "The code holds a private key for this camera", pal.text_muted,
                      center=(card.centerx, card.bottom + 50), max_w=card.width)
        else:
            draw_rrect(canvas, card, pal.surface, radius=R_LG, border=pal.border_dim)
            draw_circle(canvas, (card.centerx, card.centery - 34), 34, pal.surface_alt)
            draw_icon(canvas, "wifi", card.centerx, card.centery - 36, 30, pal.text_sec)
            msg = "Phone gallery is off" if not state.phone_available else "No Wi-Fi connection"
            blit_text(canvas, fonts.subtitle, msg, pal.fg, center=(card.centerx, card.centery + 22))
            blit_text(canvas, fonts.caption, "Turn on your phone's hotspot or", pal.text_sec,
                      center=(card.centerx, card.centery + 48))
            blit_text(canvas, fonts.caption, "come back in range of home Wi-Fi", pal.text_sec,
                      center=(card.centerx, card.centery + 66))

        # right column: steps, network, status, new link
        x0 = card.right + 24
        col_w = _W - _M - x0
        steps = (
            ("Point your phone's camera", "at the code on the left"),
            ("Tap the link that appears", "no app needed"),
            ("Browse, save, shoot", "favourites, before/after, remote"),
        )
        y = 72
        for i, (a, b) in enumerate(steps):
            draw_circle(canvas, (x0 + 13, y + 14), 13, pal.selected_bg if i == 0 else pal.surface_alt)
            blit_text(canvas, fonts.badge, str(i + 1), pal.selected_fg if i == 0 else pal.fg, center=(x0 + 13, y + 14))
            blit_text(canvas, fonts.body_bold, a, pal.fg, midleft=(x0 + 36, y + 6), max_w=col_w - 36)
            blit_text(canvas, fonts.caption, b, pal.text_muted, midleft=(x0 + 36, y + 24), max_w=col_w - 36)
            y += 50

        net = pygame.Rect(x0, 232, col_w, 70)
        draw_rrect(canvas, net, pal.surface, radius=R_LG, border=pal.border_dim)
        draw_icon(canvas, "wifi", net.x + 26, net.y + 26, 20, pal.fg)
        ssid = stats.wifi_ssid if stats.wifi_connected and stats.wifi_ssid else ("Connected" if stats.wifi_connected else "Not connected")
        blit_text(canvas, fonts.body_bold, ssid, pal.fg, midleft=(net.x + 46, net.y + 24), max_w=net.width - 60)
        blit_text(canvas, fonts.caption, "Phone on this Wi-Fi, or camera", pal.text_muted, midleft=(net.x + 46, net.y + 43),
                  max_w=net.width - 56)
        blit_text(canvas, fonts.caption, "on your phone's hotspot", pal.text_muted, midleft=(net.x + 46, net.y + 58),
                  max_w=net.width - 56)

        pill = pygame.Rect(x0, 316, col_w, 40)
        if state.phone_clients:
            draw_rrect(canvas, pill, pal.selected_bg, radius=20)
            draw_circle(canvas, (pill.x + 22, pill.centery), 5, pal.selected_fg)
            n = state.phone_clients
            blit_text(canvas, fonts.body_bold, f"{n} phone{'s' if n != 1 else ''} connected", pal.selected_fg,
                      midleft=(pill.x + 36, pill.centery), max_w=pill.width - 46)
        else:
            draw_rrect(canvas, pill, pal.surface, radius=20, border=pal.border_dim)
            draw_icon(canvas, "phone", pill.x + 22, pill.centery, 16, pal.text_sec)
            blit_text(canvas, fonts.body, "Waiting for a phone…", pal.text_sec, midleft=(pill.x + 38, pill.centery),
                      max_w=pill.width - 48)

        r_new = pygame.Rect(x0, 400, col_w, 44)
        self._text_button(canvas, fonts, pal, state, r_new, "New link", radius=12, font=fonts.body_bold,
                          disabled=not state.phone_available)
        blit_text(canvas, fonts.caption, "Signs out every phone", pal.text_muted, center=(r_new.centerx, r_new.bottom + 16))
        if state.phone_available:
            hits.append(HitBox(r_new, "phone_new_link"))
        return hits

    # ------------------------------------------------------------------ error

    def _render_error_screen(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        box = pygame.Rect(100, 84, 440, 280)
        draw_rrect(canvas, box, pal.surface, radius=20, border=pal.border_dim)
        draw_circle(canvas, (box.centerx, box.y + 54), 30, pal.surface_alt)
        draw_icon(canvas, "warn", box.centerx, box.y + 52, 28, pal.fg)
        blit_text(canvas, fonts.title, "Camera needs attention", pal.fg, center=(box.centerx, box.y + 112))
        msg = state.fatal_error or "Camera unavailable. Check the ribbon cable."
        # wrap the message onto at most two lines
        words, lines, cur = msg.split(), [], ""
        for w in words:
            trial = f"{cur} {w}".strip()
            if text_width(fonts.body, trial) <= box.width - 64 or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        if len(lines) > 2:
            lines = [lines[0], " ".join(lines[1:])]
        for li, line in enumerate(lines[:2]):
            blit_text(canvas, fonts.body, line, pal.text_sec, center=(box.centerx, box.y + 144 + li * 22),
                      max_w=box.width - 64)

        r_retry = pygame.Rect(box.x + 32, box.bottom - 72, 180, 48)
        r_set = pygame.Rect(box.right - 212, box.bottom - 72, 180, 48)
        self._text_button(canvas, fonts, pal, state, r_retry, "Retry camera", primary=True, radius=12, font=fonts.body_bold)
        self._text_button(canvas, fonts, pal, state, r_set, "Settings", icon="settings", radius=12, font=fonts.body_bold)
        hits.append(HitBox(r_retry, "retry_camera"))
        hits.append(HitBox(r_set, "open_settings"))
        return hits
