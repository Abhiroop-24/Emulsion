"""Modern strict-monochrome RetroCam UI screens (Dark & Light modes, 640x480 logical)."""

from __future__ import annotations

from pathlib import Path
import time
import numpy as np
from PIL import Image
import pygame

from retrocam.camera.controls import format_shutter_us
from retrocam.config.presets_schema import PresetDefinition
from retrocam.config.schema import RetroCamConfig
from retrocam.looks.registry import render_preset_thumbnail
from retrocam.storage.db import PhotoRecord
from retrocam.system.monitor import SystemStats
from retrocam.ui.state import (
    AppScreen,
    METERING_LABELS,
    PRESET_GROUPS,
    UiState,
)
from retrocam.ui.theme import (
    HitBox,
    ThemeFonts,
    UiPalette,
    draw_alpha_rect,
    draw_icon,
    draw_panel,
    draw_slider_bar,
    draw_toggle_switch,
    get_palette,
)


_ASSETS_DIR = Path(__file__).resolve().parents[3] / "assets"


class UiRenderer:
    """Renders all RetroCam monochrome screens in Dark & Light mode with lazy preset thumbnails."""

    def __init__(self, cfg: RetroCamConfig) -> None:
        self.cfg = cfg
        self.fonts: ThemeFonts | None = None
        self._thumb_cache: dict[str, pygame.Surface] = {}
        self._full_cache: tuple[str, pygame.Surface] | None = None
        self._preset_ref_img: Image.Image | None = None
        self._preset_thumb_cache: dict[str, pygame.Surface] = {}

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

    def _get_preset_thumb_surface(self, pid: str, size: tuple[int, int] = (122, 92)) -> pygame.Surface:
        cached = self._preset_thumb_cache.get(pid)
        if cached is not None:
            return cached
        if self._preset_ref_img is None:
            ref_path = _ASSETS_DIR / "preset_ref.jpg"
            if ref_path.exists():
                with Image.open(ref_path) as im:
                    self._preset_ref_img = im.convert("RGB")
            else:
                from retrocam.camera.fake_backend import make_fixture_scene
                self._preset_ref_img = Image.fromarray(make_fixture_scene(160, 120))
        pdef = self._preset_def(pid)
        thumb_im = render_preset_thumbnail(
            self._preset_ref_img,
            pdef,
            thumb_size=size,
            luts_dir=_ASSETS_DIR / "luts",
        )
        surf = pygame.image.frombuffer(thumb_im.tobytes(), thumb_im.size, "RGB").convert()
        self._preset_thumb_cache[pid] = surf
        return surf

    def _btn_state(self, rect: pygame.Rect, state: UiState, *, selected: bool = False, disabled: bool = False) -> str:
        if disabled:
            return "disabled"
        if selected:
            return "selected"
        if state.hover_pos and rect.collidepoint(state.hover_pos):
            return "hover"
        return "normal"

    def _load_thumb_surface(self, path_str: str, size: tuple[int, int]) -> pygame.Surface | None:
        key = f"{path_str}:{size[0]}x{size[1]}"
        cached = self._thumb_cache.get(key)
        if cached is not None:
            return cached
        p = Path(path_str)
        if not p.exists():
            return None
        try:
            with Image.open(p) as im:
                rgb = im.convert("RGB")
                rgb.thumbnail(size, Image.Resampling.BILINEAR)
                surf = pygame.image.frombuffer(rgb.tobytes(), rgb.size, "RGB").convert()
            if len(self._thumb_cache) > 64:
                self._thumb_cache.clear()
            self._thumb_cache[key] = surf
            return surf
        except Exception:
            return None

    def _load_full_surface(self, path_str: str, box_size: tuple[int, int]) -> pygame.Surface | None:
        if self._full_cache and self._full_cache[0] == path_str:
            return self._full_cache[1]
        p = Path(path_str)
        if not p.exists():
            return None
        try:
            with Image.open(p) as im:
                rgb = im.convert("RGB")
                rgb.thumbnail(box_size, Image.Resampling.BILINEAR)
                surf = pygame.image.frombuffer(rgb.tobytes(), rgb.size, "RGB").convert()
            self._full_cache = (path_str, surf)
            return surf
        except Exception:
            return None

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
            AppScreen.FULL_MENU,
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
        elif state.screen == AppScreen.ERROR:
            hitboxes.extend(self._render_error_screen(canvas, fonts, pal, state))

        toast = state.active_toast()
        if toast and state.screen != AppScreen.ERROR:
            t_rect = pygame.Rect(130, 52, 380, 34)
            draw_alpha_rect(canvas, t_rect, pal.scrim_rgba, radius=17)
            pygame.draw.rect(canvas, pal.border_bright, t_rect, width=1, border_radius=17)
            txt_s = fonts.body_bold.render(toast[:40], True, pal.fg)
            canvas.blit(txt_s, txt_s.get_rect(center=t_rect.center))

        return hitboxes

    def _blit_live_feed(
        self,
        canvas: pygame.Surface,
        live_frame: np.ndarray | None,
        fonts: ThemeFonts,
        pal: UiPalette,
        cam_error: str | None,
    ) -> None:
        if live_frame is not None and live_frame.ndim == 3:
            fh, fw = live_frame.shape[:2]
            surf = pygame.image.frombuffer(memoryview(live_frame), (fw, fh), "RGB")
            if (fw, fh) == (640, 480):
                canvas.blit(surf, (0, 0))
            else:
                # Match canvas 32-bit pixel format before smoothscale to prevent 24-bit stride bugs
                surf_c = surf.convert(canvas)
                pygame.transform.smoothscale(surf_c, (640, 480), canvas)
            return
        canvas.fill(pal.bg)
        msg = cam_error or "INITIALIZING CAMERA..."
        box = pygame.Rect(130, 200, 380, 76)
        draw_panel(canvas, box, palette=pal, radius=14)
        t = fonts.body_bold.render(msg[:38], True, pal.text_sec)
        canvas.blit(t, t.get_rect(center=box.center))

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
            pygame.draw.rect(canvas, (255, 255, 255), (0, 0, 640, 480), 3)
            return hits

        # Minimalist corner framing ticks instead of heavy crosshair
        tk_col = (240, 240, 240, 175)
        ov = pygame.Surface((640, 480), pygame.SRCALPHA)
        for cx, cy, dx, dy in ((20, 58, 14, 14), (620, 58, -14, 14), (20, 404, 14, -14), (620, 404, -14, -14)):
            pygame.draw.line(ov, tk_col, (cx, cy), (cx + dx, cy), 1)
            pygame.draw.line(ov, tk_col, (cx, cy), (cx, cy + dy), 1)
        # Subtle center focus dot/ticks
        pygame.draw.line(ov, (240, 240, 240, 125), (314, 236), (326, 236), 1)
        pygame.draw.line(ov, (240, 240, 240, 125), (320, 230), (320, 242), 1)
        canvas.blit(ov, (0, 0))

        # Floating Top Bar (translucent modern pill strip)
        draw_alpha_rect(canvas, pygame.Rect(0, 0, 640, 44), pal.bar_rgba)

        mode_label = "MANUAL" if state.mode == "manual" else (
            "AUTO" if state.scene_key == "auto" else state.scene_key.upper()[:8]
        )
        r_mode = pygame.Rect(10, 6, 86, 32)
        fg = draw_panel(canvas, r_mode, palette=pal, state=self._btn_state(r_mode, state, selected=(state.mode != "auto")), radius=16, border_width=0 if state.mode == "auto" else 1, translucent=True)
        tm = fonts.badge.render(mode_label, True, fg)
        canvas.blit(tm, tm.get_rect(center=r_mode.center))
        hits.append(HitBox(r_mode, "open_mode"))

        preset = self._preset_def(state.look_id)
        r_look = pygame.Rect(102, 6, 118, 32)
        fg = draw_panel(canvas, r_look, palette=pal, state=self._btn_state(r_look, state, selected=(preset.id != "none")), radius=16, border_width=0, translucent=True)
        lbl_t = fonts.badge.render(preset.short_label[:10], True, fg)
        canvas.blit(lbl_t, lbl_t.get_rect(center=r_look.center))
        hits.append(HitBox(r_look, "open_presets"))

        r_zoom = pygame.Rect(226, 6, 44, 32)
        fg = draw_panel(canvas, r_zoom, palette=pal, state=self._btn_state(r_zoom, state, selected=(state.zoom > 1.01)), radius=16, border_width=0, translucent=True)
        tz = fonts.badge.render(f"{state.zoom:.0f}x", True, fg)
        canvas.blit(tz, tz.get_rect(center=r_zoom.center))
        hits.append(HitBox(r_zoom, "cycle_zoom"))

        r_tmr = pygame.Rect(276, 6, 60, 32)
        fg = draw_panel(canvas, r_tmr, palette=pal, state=self._btn_state(r_tmr, state, selected=(state.timer_sec > 0)), radius=16, border_width=0, translucent=True)
        draw_icon(canvas, "timer", r_tmr.x + 15, r_tmr.centery, 14, fg)
        tmr_lbl = f"{state.timer_sec}s" if state.timer_sec > 0 else "OFF"
        canvas.blit(fonts.badge.render(tmr_lbl, True, fg), (r_tmr.x + 26, r_tmr.y + 9))
        hits.append(HitBox(r_tmr, "cycle_timer"))

        # Optional cosmetic instant film-pack pill OR background processing indicator
        right_x = 342
        if state.processing_pending > 0:
            proc_r = pygame.Rect(right_x, 7, 84, 30)
            fg_p = draw_panel(canvas, proc_r, palette=pal, state="selected", radius=15)
            tp = fonts.badge.render(f"DEV {state.processing_pending}", True, fg_p)
            canvas.blit(tp, tp.get_rect(center=proc_r.center))
        elif state.pack_counter_enabled and preset.pack_counter:
            pack_r = pygame.Rect(right_x, 7, 68, 30)
            fg_pk = draw_panel(canvas, pack_r, palette=pal, state=self._btn_state(pack_r, state), radius=15, border_width=1, translucent=True)
            tp = fonts.badge.render(f"PK {state.pack_shots_left}/{state.pack_capacity}", True, fg_pk)
            canvas.blit(tp, tp.get_rect(center=pack_r.center))
            hits.append(HitBox(pack_r, "reset_pack"))
        else:
            disk_gb = stats.disk_free_mb / 1024.0
            disk_txt = "LOW!" if stats.disk_low else f"{disk_gb:.1f}G"
            q_pending = sync_summary.get("pending", 0) + sync_summary.get("failed", 0) + sync_summary.get("uploading", 0)
            sync_txt = f"Q:{q_pending}" if (state.sync_enabled and q_pending > 0) else ("SYNC" if state.sync_enabled else "LOC")
            temp_txt = f"{int(round(stats.cpu_temp_c))}C" if stats.cpu_temp_c is not None else ""
            info_line = f"{disk_txt} {sync_txt} {temp_txt}".strip()
            canvas.blit(fonts.readout_sm.render(info_line, True, pal.text_sec), (right_x + 4, 15))

        if stats.undervoltage_now or stats.throttled_now or not stats.clock_synced:
            draw_icon(canvas, "warn", 542, 22, 15, pal.fg)

        # Quick Theme Switch Button (Moon/Sun monochrome glyph)
        r_theme = pygame.Rect(556, 6, 34, 32)
        fg_th = draw_panel(canvas, r_theme, palette=pal, state=self._btn_state(r_theme, state), radius=16, border_width=0, translucent=True)
        draw_icon(canvas, "sun" if pal.mode == "light" else "moon", r_theme.centerx, r_theme.centery, 16, fg_th)
        hits.append(HitBox(r_theme, "toggle_theme"))

        # Precision 8-tooth Anti-aliased Settings Gear Button
        r_set = pygame.Rect(596, 6, 34, 32)
        fg_st = draw_panel(canvas, r_set, palette=pal, state=self._btn_state(r_set, state), radius=16, border_width=0, translucent=True)
        draw_icon(canvas, "settings", r_set.centerx, r_set.centery, 18, fg_st)
        hits.append(HitBox(r_set, "open_settings"))

        # Modern Floating Bottom Deck (borderless frosted telemetry + controls)
        draw_alpha_rect(canvas, pygame.Rect(0, 412, 640, 68), pal.bar_rgba)
        iso_disp = state.iso if state.mode == "manual" else state.live_iso
        shut_disp = format_shutter_us(state.shutter_us if state.mode == "manual" else state.live_shutter_us)
        ev_disp = f"{state.ev:+.1f}"
        wb_disp = f"{state.wb_kelvin}K" if state.wb_kelvin else state.wb_preset.upper()[:4]

        pills = [
            (pygame.Rect(10, 421, 54, 50), "ISO", str(iso_disp), 1),
            (pygame.Rect(68, 421, 66, 50), "SHUT", shut_disp, 0),
            (pygame.Rect(138, 421, 48, 50), "EV", ev_disp, 2),
            (pygame.Rect(190, 421, 54, 50), "WB", wb_disp, 3),
        ]
        for rect, lbl, val, dial_idx in pills:
            is_hov = state.hover_pos and rect.collidepoint(state.hover_pos)
            if is_hov:
                draw_panel(canvas, rect, palette=pal, state="hover", radius=10, border_width=0, translucent=True)
            canvas.blit(fonts.micro.render(lbl, True, pal.text_muted), (rect.x + 6, rect.y + 6))
            canvas.blit(fonts.readout.render(val[:6], True, pal.fg), (rect.x + 6, rect.y + 24))
            hits.append(HitBox(rect, "open_manual_dial", dial_idx))

        # Modern Area Histogram (smooth silhouette without clunky border)
        h_rect = pygame.Rect(250, 424, 90, 44)
        draw_alpha_rect(canvas, h_rect, (*pal.surface, 150), radius=8)
        if histogram is not None and len(histogram) >= 32:
            step = max(1, len(histogram) // 38)
            bars = histogram[::step][:38]
            bx0 = h_rect.x + 7
            by_base = h_rect.bottom - 6
            pts: list[tuple[int, int]] = [(bx0, by_base)]
            for i, norm_v in enumerate(bars):
                bh = max(1, int(round(float(norm_v) * 31)))
                pts.append((bx0 + i * 2, by_base - bh))
            pts.append((bx0 + (len(bars) - 1) * 2, by_base))
            if len(pts) >= 3:
                h_ov = pygame.Surface((h_rect.width, h_rect.height), pygame.SRCALPHA)
                local_pts = [(px - h_rect.x, py - h_rect.y) for px, py in pts]
                pygame.draw.polygon(h_ov, (*pal.fg, 165), local_pts)
                pygame.draw.aalines(h_ov, (*pal.fg, 240), False, local_pts[1:-1])
                canvas.blit(h_ov, h_rect.topleft)

        # Quick Menu (Fn) + Preset Carousel Button
        r_fn = pygame.Rect(348, 422, 46, 48)
        fg_fn = draw_panel(canvas, r_fn, palette=pal, state=self._btn_state(r_fn, state), radius=12, border_width=0, translucent=True)
        tfn = fonts.subtitle.render("Fn", True, fg_fn)
        canvas.blit(tfn, tfn.get_rect(center=r_fn.center))
        hits.append(HitBox(r_fn, "open_quick"))

        r_pr = pygame.Rect(400, 422, 52, 48)
        fg_pr = draw_panel(canvas, r_pr, palette=pal, state=self._btn_state(r_pr, state, selected=(preset.id != "none")), radius=12, border_width=0, translucent=True)
        draw_icon(canvas, "presets", r_pr.centerx, r_pr.centery - 6, 20, fg_pr)
        tpl = fonts.micro.render("LUT", True, fg_pr)
        canvas.blit(tpl, tpl.get_rect(center=(r_pr.centerx, r_pr.bottom - 9)))
        hits.append(HitBox(r_pr, "open_presets"))

        # Gallery Rounded Thumbnail
        r_gal = pygame.Rect(458, 422, 54, 48)
        fg_g = draw_panel(canvas, r_gal, palette=pal, state=self._btn_state(r_gal, state), radius=12, border_width=1, translucent=True)
        thumb_surf = self._load_thumb_surface(str(latest_thumb_path), (48, 42)) if latest_thumb_path else None
        if thumb_surf is not None:
            canvas.blit(thumb_surf, thumb_surf.get_rect(center=r_gal.center))
            pygame.draw.rect(canvas, pal.border_bright, r_gal, width=1, border_radius=12)
        else:
            draw_icon(canvas, "gallery", r_gal.centerx, r_gal.centery, 22, fg_g)
        hits.append(HitBox(r_gal, "open_gallery"))

        # Modern Leica-style Precision Shutter Button
        r_shut = pygame.Rect(520, 419, 110, 54)
        is_hov = bool(state.hover_pos and r_shut.collidepoint(state.hover_pos))
        fg_s = draw_panel(canvas, r_shut, palette=pal, state="hover" if is_hov else "selected", radius=27, border_width=1 if is_hov else 0)
        draw_icon(canvas, "shutter", r_shut.x + 28, r_shut.centery, 30, fg_s)
        b_lbl = f"BURST x{state.burst_count}" if state.burst_count > 1 else "SHOT"
        tsh = fonts.badge.render(b_lbl, True, fg_s)
        canvas.blit(tsh, tsh.get_rect(midleft=(r_shut.x + 48, r_shut.centery)))
        hits.append(HitBox(r_shut, "shutter"))
        return hits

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
            pygame.draw.rect(canvas, (255, 255, 255), (0, 0, 640, 480), 3)
            return hits

        card = pygame.Rect(195, 114, 250, 236)
        draw_alpha_rect(canvas, card, pal.scrim_rgba, radius=20)
        pygame.draw.rect(canvas, pal.border_mid, card, 1, border_radius=20)
        if state.countdown_active:
            lbl = str(max(1, state.countdown_remaining))
            num = fonts.countdown.render(lbl, True, pal.fg)
            canvas.blit(num, num.get_rect(center=(card.centerx, card.y + 88)))
            sub = fonts.badge.render("SELF-TIMER", True, pal.text_sec)
            canvas.blit(sub, sub.get_rect(center=(card.centerx, card.y + 152)))
            r_cancel = pygame.Rect(card.x + 35, card.bottom - 56, 180, 42)
            fg = draw_panel(canvas, r_cancel, palette=pal, state=self._btn_state(r_cancel, state), radius=21)
            t = fonts.body_bold.render("CANCEL", True, fg)
            canvas.blit(t, t.get_rect(center=r_cancel.center))
            hits.append(HitBox(r_cancel, "cancel_capture"))
        else:
            txt = f"CAPTURING ({max(1, state.burst_remaining)})" if state.burst_count > 1 else "CAPTURING..."
            t = fonts.title.render(txt, True, pal.fg)
            canvas.blit(t, t.get_rect(center=card.center))
        return hits

    def _render_presets(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        # Header Row
        canvas.blit(fonts.title.render("PRESETS", True, pal.fg), (16, 14))
        cur_preset = self._preset_def(state.look_id)
        cnt_lbl = fonts.readout_sm.render(f"{len(self.cfg.presets.ordered_ids)} LOOKS", True, pal.text_muted)
        canvas.blit(cnt_lbl, (118, 20))

        # Star toggle for current preset (up to 6 favs)
        is_fav = cur_preset.id in state.favorites
        r_fav = pygame.Rect(410, 10, 98, 36)
        fg_f = draw_panel(canvas, r_fav, palette=pal, state=self._btn_state(r_fav, state, selected=is_fav), radius=18)
        draw_icon(canvas, "star_filled" if is_fav else "star", r_fav.x + 22, r_fav.centery, 16, fg_f)
        tf = fonts.badge.render("FAV", True, fg_f)
        canvas.blit(tf, (r_fav.x + 40, r_fav.y + 10))
        hits.append(HitBox(r_fav, "preset_toggle_fav", cur_preset.id))

        r_back = pygame.Rect(516, 10, 108, 36)
        fg_b = draw_panel(canvas, r_back, palette=pal, state=self._btn_state(r_back, state, selected=True), radius=18)
        tb = fonts.body_bold.render("SHOOT", True, fg_b)
        canvas.blit(tb, tb.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "go_live"))

        # Group Filter Tabs: FAV, ALL, A..E
        x_tab = 14
        for code, title in PRESET_GROUPS:
            w_tab = 80 if code in ("FAV", "ALL") else 86
            tr = pygame.Rect(x_tab, 56, w_tab, 32)
            active_g = state.preset_group == code
            fg_t = draw_panel(canvas, tr, palette=pal, state=self._btn_state(tr, state, selected=active_g), radius=16)
            if code == "FAV":
                draw_icon(canvas, "star_filled", tr.x + 25, tr.centery, 12, fg_t)
                ts = fonts.badge.render(str(len(state.favorites)), True, fg_t)
                canvas.blit(ts, ts.get_rect(midleft=(tr.x + 36, tr.centery)))
            else:
                ts = fonts.badge.render(title, True, fg_t)
                canvas.blit(ts, ts.get_rect(center=tr.center))
            hits.append(HitBox(tr, "preset_group", code))
            x_tab += w_tab + 6

        # Visual Preset Carousel (4 cards per page)
        ids = self._filtered_preset_ids(state)
        per_page = 4
        if cur_preset.id in ids and state.preset_scroll >= len(ids):
            state.preset_scroll = (ids.index(cur_preset.id) // per_page) * per_page
        max_scroll = max(0, len(ids) - per_page)
        state.preset_scroll = max(0, min(max_scroll, state.preset_scroll))
        visible = ids[state.preset_scroll : state.preset_scroll + per_page]

        # Carousel Left/Right Chevrons
        r_prev = pygame.Rect(10, 154, 28, 70)
        r_next = pygame.Rect(602, 154, 28, 70)
        fg_p = draw_panel(canvas, r_prev, palette=pal, state=self._btn_state(r_prev, state, disabled=(state.preset_scroll == 0)), radius=10)
        fg_n = draw_panel(canvas, r_next, palette=pal, state=self._btn_state(r_next, state, disabled=(state.preset_scroll >= max_scroll)), radius=10)
        draw_icon(canvas, "back", r_prev.centerx, r_prev.centery, 16, fg_p)
        draw_icon(canvas, "chevron_r", r_next.centerx, r_next.centery, 16, fg_n)
        hits.append(HitBox(r_prev, "preset_page", -per_page))
        hits.append(HitBox(r_next, "preset_page", per_page))

        for i, pid in enumerate(visible):
            pdef = self._preset_def(pid)
            card = pygame.Rect(44 + i * 139, 102, 132, 174)
            is_sel = pid == state.look_id
            fg_c = draw_panel(canvas, card, palette=pal, state=self._btn_state(card, state, selected=is_sel), radius=12, border_width=2 if is_sel else 1)

            tsurf = self._get_preset_thumb_surface(pid, (118, 90))
            thumb_rect = tsurf.get_rect(center=(card.centerx, card.y + 54))
            canvas.blit(tsurf, thumb_rect)
            pygame.draw.rect(canvas, pal.border_dim, thumb_rect, width=1)

            if pid in state.favorites:
                star_bg = pygame.Rect(card.right - 24, card.y + 6, 18, 18)
                draw_alpha_rect(canvas, star_bg, (0, 0, 0, 170), radius=9)
                draw_icon(canvas, "star_filled", star_bg.centerx, star_bg.centery, 11, (255, 255, 255))

            lbl_s = fonts.card_title.render(pdef.label[:18], True, fg_c)
            canvas.blit(lbl_s, lbl_s.get_rect(center=(card.centerx, card.bottom - 50)))

            meta_col = pal.selected_fg if is_sel else pal.text_sec
            grp_lbl = f"{pdef.group_code or 'NAT'} · {pdef.frame.style[:6].upper() if pdef.frame.style != 'none' else 'FULL'}"
            ms = fonts.micro.render(grp_lbl, True, meta_col)
            canvas.blit(ms, ms.get_rect(center=(card.centerx, card.bottom - 26)))
            hits.append(HitBox(card, "preset_select", pid))

        # Info Card for currently selected preset
        info_r = pygame.Rect(14, 286, 612, 60)
        draw_panel(canvas, info_r, palette=pal, radius=12)
        canvas.blit(fonts.subtitle.render(cur_preset.label, True, pal.fg), (28, 294))
        badge_x = 240
        tags = []
        if cur_preset.lut is not None:
            tags.append("3D LUT")
        else:
            tags.append("PROCEDURAL")
        if cur_preset.frame.style != "none":
            tags.append(cur_preset.frame.style.replace("_", " ").upper())
        if cur_preset.stamp.type == "led_7seg":
            tags.append("LED DATE")
        tag_s = fonts.badge.render("  ·  ".join(tags), True, pal.text_sec)
        canvas.blit(tag_s, (badge_x, 297))
        desc_s = fonts.readout_sm.render(cur_preset.description[:72], True, pal.text_sec)
        canvas.blit(desc_s, (28, 321))

        # Parameter Dock: Strength Slider, Frame Toggle, Artifacts Toggle
        dock_r = pygame.Rect(14, 356, 612, 112)
        draw_panel(canvas, dock_r, palette=pal, radius=14)

        # Strength slider row
        canvas.blit(fonts.body_bold.render("Strength", True, pal.fg), (28, 372))
        pct_s = fonts.readout.render(f"{int(round(state.look_strength * 100))}%", True, pal.fg)
        canvas.blit(pct_s, (dock_r.right - pct_s.get_width() - 20, 370))
        slider_r = pygame.Rect(128, 366, 420, 28)
        draw_slider_bar(canvas, slider_r, state.look_strength, pal)
        hits.append(HitBox(slider_r, "preset_strength_slider", slider_r))

        # Frame & Artifacts Toggles Row
        r_frame = pygame.Rect(28, 412, 276, 44)
        fg_fr = draw_panel(canvas, r_frame, palette=pal, state=self._btn_state(r_frame, state), radius=10)
        canvas.blit(fonts.body_bold.render("Film Frame", True, fg_fr), (r_frame.x + 14, r_frame.y + 13))
        draw_toggle_switch(canvas, pygame.Rect(r_frame.right - 60, r_frame.y + 10, 46, 24), state.frames_enabled, pal)
        hits.append(HitBox(r_frame, "toggle_frames"))

        r_art = pygame.Rect(322, 412, 288, 44)
        fg_ar = draw_panel(canvas, r_art, palette=pal, state=self._btn_state(r_art, state), radius=10)
        canvas.blit(fonts.body_bold.render("Grain / Leaks / Chem", True, fg_ar), (r_art.x + 14, r_art.y + 13))
        draw_toggle_switch(canvas, pygame.Rect(r_art.right - 60, r_art.y + 10, 46, 24), state.artifacts_enabled, pal)
        hits.append(HitBox(r_art, "toggle_artifacts"))

        return hits

    def _render_quick_menu(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        panel = pygame.Rect(14, 52, 612, 374)
        draw_alpha_rect(canvas, panel, pal.scrim_rgba, radius=18)
        pygame.draw.rect(canvas, pal.border_mid, panel, 1, border_radius=18)

        canvas.blit(fonts.title.render("QUICK MENU", True, pal.fg), (30, 68))
        r_back = pygame.Rect(514, 62, 98, 36)
        fg = draw_panel(canvas, r_back, palette=pal, state=self._btn_state(r_back, state), radius=18)
        t_b = fonts.body_bold.render("DONE", True, fg)
        canvas.blit(t_b, t_b.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "go_live"))

        mode_val = "MANUAL" if state.mode == "manual" else state.scene_key.upper()
        wb_val = f"{state.wb_kelvin}K" if state.wb_kelvin else state.wb_preset.upper()
        cur_p = self._preset_def(state.look_id)
        tiles = [
            ("SCENE / MODE", mode_val, "quick_tile", 0),
            ("PRESET", cur_p.short_label, "open_presets", 1),
            ("STRENGTH", f"{int(round(state.look_strength * 100))}%", "quick_tile", 2),
            ("TIMER", f"{state.timer_sec}s" if state.timer_sec else "OFF", "quick_tile", 3),
            ("BURST", f"{state.burst_count}x" if state.burst_count > 1 else "SINGLE", "quick_tile", 4),
            ("ZOOM", f"{state.zoom:.0f}x", "quick_tile", 5),
            ("WHITE BAL", wb_val, "quick_tile", 6),
            ("THEME / ALL", pal.mode.upper(), "open_full_menu", 7),
        ]
        for idx, (title, val, action, payload) in enumerate(tiles):
            col = idx % 4
            row = idx // 4
            rect = pygame.Rect(28 + col * 148, 118 + row * 146, 138, 134)
            is_sel = state.quick_focus == idx
            fg = draw_panel(canvas, rect, palette=pal, state=self._btn_state(rect, state, selected=is_sel), radius=14)
            sub_col = pal.selected_fg if is_sel else pal.text_sec
            canvas.blit(fonts.micro.render(title, True, sub_col), (rect.x + 12, rect.y + 14))
            val_surf = fonts.subtitle.render(val[:10], True, fg)
            canvas.blit(val_surf, (rect.x + 12, rect.y + 62))
            hits.append(HitBox(rect, action, payload))
        return hits

    def _render_full_menu(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        canvas.blit(fonts.title.render("CAMERA MENU", True, pal.fg), (16, 16))
        r_back = pygame.Rect(520, 10, 106, 38)
        fg = draw_panel(canvas, r_back, palette=pal, state=self._btn_state(r_back, state), radius=19)
        t_b = fonts.body_bold.render("BACK", True, fg)
        canvas.blit(t_b, t_b.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "go_live"))

        tabs = ["SHOOT", "EXPOSURE", "PRESETS", "SYSTEM"]
        for i, tab_name in enumerate(tabs):
            tr = pygame.Rect(14, 64 + i * 98, 134, 88)
            fg = draw_panel(canvas, tr, palette=pal, state=self._btn_state(tr, state, selected=(state.menu_tab == i)), radius=14)
            ts = fonts.body_bold.render(tab_name, True, fg)
            canvas.blit(ts, ts.get_rect(center=tr.center))
            hits.append(HitBox(tr, "menu_tab", i))

        rows = self._menu_rows_for_tab(state, pal)
        for idx, (row_key, label, val_str) in enumerate(rows[:6]):
            rr = pygame.Rect(162, 64 + idx * 66, 464, 56)
            is_sel = state.menu_row == idx
            fg = draw_panel(canvas, rr, palette=pal, state=self._btn_state(rr, state, selected=is_sel), radius=12)
            canvas.blit(fonts.body_bold.render(label, True, fg), (rr.x + 14, rr.y + 18))
            v_s = fonts.readout.render(val_str[:12], True, fg)
            canvas.blit(v_s, (rr.right - v_s.get_width() - 62, rr.y + 18))

            r_dec = pygame.Rect(rr.right - 160, rr.y + 8, 42, 40)
            r_inc = pygame.Rect(rr.right - 52, rr.y + 8, 42, 40)
            fg_d = draw_panel(canvas, r_dec, palette=pal, state=self._btn_state(r_dec, state), radius=10)
            fg_i = draw_panel(canvas, r_inc, palette=pal, state=self._btn_state(r_inc, state), radius=10)
            draw_icon(canvas, "back", r_dec.centerx, r_dec.centery, 16, fg_d)
            draw_icon(canvas, "chevron_r", r_inc.centerx, r_inc.centery, 16, fg_i)
            hits.append(HitBox(r_dec, "menu_adj", (row_key, -1, idx)))
            hits.append(HitBox(r_inc, "menu_adj", (row_key, 1, idx)))
            hits.append(HitBox(pygame.Rect(rr.x, rr.y, rr.width - 164, rr.height), "menu_select", idx))
        return hits

    def _menu_rows_for_tab(self, state: UiState, pal: UiPalette) -> list[tuple[str, str, str]]:
        if state.menu_tab == 0:
            return [
                ("mode_scene", "Shoot Mode", "MANUAL" if state.mode == "manual" else state.scene_key.upper()),
                ("timer", "Self-Timer", f"{state.timer_sec}s" if state.timer_sec else "OFF"),
                ("burst", "Burst Count", f"{state.burst_count}"),
                ("zoom", "Digital Zoom", f"{state.zoom:.0f}x"),
                ("image_size", "Image Size", state.image_size.upper()),
                ("save_dng", "Save RAW DNG", "ON" if state.save_dng else "OFF"),
            ]
        if state.menu_tab == 1:
            return [
                ("shutter", "Shutter", format_shutter_us(state.shutter_us)),
                ("iso", "ISO", str(state.iso)),
                ("ev", "Exposure Comp", f"{state.ev:+.1f}"),
                ("wb", "White Balance", f"{state.wb_kelvin}K" if state.wb_kelvin else state.wb_preset.upper()),
                ("metering", "Metering", METERING_LABELS.get(state.metering_mode, "CTR")),
                ("sharpen", "Mild Sharpen", "ON" if state.mild_sharpen else "OFF"),
            ]
        if state.menu_tab == 2:
            cur_p = self._preset_def(state.look_id)
            return [
                ("look", "Active Preset", cur_p.short_label),
                ("look_strength", "Strength", f"{int(round(state.look_strength * 100))}%"),
                ("polaroid_frame", "Film Frames", "ON" if state.frames_enabled else "OFF"),
                ("artifacts", "Film Artifacts", "ON" if state.artifacts_enabled else "OFF"),
                ("live_preview", "Live Preview", "ON" if state.live_look_preview else "OFF"),
                ("date_stamp", "Date Stamp", "ON" if state.date_stamp else "OFF"),
            ]
        return [
            ("theme", "UI Theme", pal.mode.upper()),
            ("rotation", "Sensor Flip", f"{state.rotation_deg} DEG"),
            ("calibration", "Flat-Field Cal", "ON" if state.calibration_enabled else "OFF"),
            ("sync", "Cloud Sync", "ON" if state.sync_enabled else "OFF"),
            ("open_settings", "All Settings", "OPEN >"),
        ]

    def _render_manual(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        dock = pygame.Rect(0, 316, 640, 164)
        draw_alpha_rect(canvas, dock, pal.bar_rgba)
        pygame.draw.line(canvas, pal.border_dim, (0, 316), (640, 316), 1)

        canvas.blit(fonts.badge.render("MANUAL DIALS  ·  WHEEL OR +/-", True, pal.text_sec), (14, 330))

        r_auto = pygame.Rect(334, 324, 92, 34)
        fg = draw_panel(canvas, r_auto, palette=pal, state=self._btn_state(r_auto, state), radius=17)
        t_a = fonts.badge.render("AUTO", True, fg)
        canvas.blit(t_a, t_a.get_rect(center=r_auto.center))
        hits.append(HitBox(r_auto, "set_auto"))

        r_shot = pygame.Rect(434, 324, 96, 34)
        fg = draw_panel(canvas, r_shot, palette=pal, state=self._btn_state(r_shot, state, selected=True), radius=17)
        t_sh = fonts.badge.render("SHOT", True, fg)
        canvas.blit(t_sh, t_sh.get_rect(center=r_shot.center))
        hits.append(HitBox(r_shot, "shutter"))

        r_done = pygame.Rect(538, 324, 90, 34)
        fg = draw_panel(canvas, r_done, palette=pal, state=self._btn_state(r_done, state), radius=17)
        t_d = fonts.badge.render("DONE", True, fg)
        canvas.blit(t_d, t_d.get_rect(center=r_done.center))
        hits.append(HitBox(r_done, "go_live"))

        dials = [
            ("SHUTTER", format_shutter_us(state.shutter_us)),
            ("ISO", str(state.iso)),
            ("EV", f"{state.ev:+.1f}"),
            ("WB", f"{state.wb_kelvin}K" if state.wb_kelvin else state.wb_preset.upper()[:5]),
            ("METER", METERING_LABELS.get(state.metering_mode, "CTR")),
        ]
        for idx, (name, val) in enumerate(dials):
            dr = pygame.Rect(10 + idx * 125, 366, 118, 106)
            is_sel = state.manual_dial == idx
            fg = draw_panel(canvas, dr, palette=pal, state=self._btn_state(dr, state, selected=is_sel), radius=14)
            sub_col = pal.selected_fg if is_sel else pal.text_muted
            canvas.blit(fonts.micro.render(name, True, sub_col), (dr.x + 12, dr.y + 10))
            canvas.blit(fonts.readout.render(val[:7], True, fg), (dr.x + 12, dr.y + 34))

            r_m = pygame.Rect(dr.x + 8, dr.bottom - 38, 46, 30)
            r_p = pygame.Rect(dr.right - 54, dr.bottom - 38, 46, 30)
            fg_m = draw_panel(canvas, r_m, palette=pal, state="normal" if is_sel else self._btn_state(r_m, state), radius=9)
            fg_p = draw_panel(canvas, r_p, palette=pal, state="normal" if is_sel else self._btn_state(r_p, state), radius=9)
            tm = fonts.body_bold.render("-", True, fg_m)
            tp = fonts.body_bold.render("+", True, fg_p)
            canvas.blit(tm, tm.get_rect(center=r_m.center))
            canvas.blit(tp, tp.get_rect(center=r_p.center))
            hits.append(HitBox(r_m, "manual_adj", (idx, -1)))
            hits.append(HitBox(r_p, "manual_adj", (idx, 1)))
            hits.append(HitBox(pygame.Rect(dr.x, dr.y, dr.width, dr.height - 40), "manual_select", idx))
        return hits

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
        canvas.blit(fonts.title.render(f"GALLERY ({len(photos)})", True, pal.fg), (16, 16))

        r_back = pygame.Rect(520, 10, 106, 38)
        fg = draw_panel(canvas, r_back, palette=pal, state=self._btn_state(r_back, state), radius=19)
        t_b = fonts.body_bold.render("BACK", True, fg)
        canvas.blit(t_b, t_b.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "gallery_back"))

        if not photos:
            box = pygame.Rect(140, 180, 360, 100)
            draw_panel(canvas, box, palette=pal, radius=16)
            t = fonts.body_bold.render("NO PHOTOS SAVED YET", True, pal.text_sec)
            canvas.blit(t, t.get_rect(center=box.center))
            return hits

        if state.gallery_fullscreen:
            idx = max(0, min(len(photos) - 1, state.gallery_index))
            rec = photos[idx]
            pdef = self._preset_def(rec.look_id)
            full_surf = self._load_full_surface(rec.abs_path, (540, 356))
            frame_rect = pygame.Rect(50, 56, 540, 356)
            pygame.draw.rect(canvas, pal.surface, frame_rect, border_radius=10)
            if full_surf is not None:
                canvas.blit(full_surf, full_surf.get_rect(center=frame_rect.center))
            pygame.draw.rect(canvas, pal.border_dim, frame_rect, 1, border_radius=10)

            # Cosmetic gallery-only instant developing veil (~6.5s fade from milky white)
            dev_end = max(state.developing_until_mono, state.recent_instant_rel_paths.get(rec.rel_path, 0.0))
            if pdef.developing_anim and now_mono < dev_end:
                rem = dev_end - now_mono
                frac = max(0.0, min(1.0, rem / max(0.5, state.developing_duration_sec)))
                veil_alpha = int(round(235 * (frac ** 1.25)))
                draw_alpha_rect(canvas, frame_rect, (244, 243, 238, veil_alpha), radius=10)
                badge_r = pygame.Rect(frame_rect.centerx - 92, frame_rect.y + 12, 184, 28)
                draw_alpha_rect(canvas, badge_r, pal.scrim_rgba, radius=14)
                dt_txt = fonts.badge.render(f"DEVELOPING... {rem:.1f}s", True, pal.fg)
                canvas.blit(dt_txt, dt_txt.get_rect(center=badge_r.center))

            if state.gallery_show_info:
                info_r = pygame.Rect(64, 300, 512, 102)
                draw_alpha_rect(canvas, info_r, pal.scrim_rgba, radius=12)
                pygame.draw.rect(canvas, pal.border_mid, info_r, 1, border_radius=12)
                l1 = f"{rec.filename} · {rec.width}x{rec.height} · {rec.size_bytes // 1024}KB"
                l2 = f"{pdef.label.upper()} ({rec.scene_mode.upper()}) · ISO {rec.iso} · {format_shutter_us(rec.shutter_us)}"
                l3 = f"SYNC: {rec.sync_status.upper()} · SEED: {rec.render_seed} · {rec.captured_at[:19]}"
                canvas.blit(fonts.badge.render(l1[:56], True, pal.fg), (info_r.x + 14, info_r.y + 12))
                canvas.blit(fonts.badge.render(l2[:56], True, pal.text_sec), (info_r.x + 14, info_r.y + 40))
                canvas.blit(fonts.badge.render(l3[:56], True, pal.text_sec), (info_r.x + 14, info_r.y + 68))

            if pdef.developing_anim:
                btns = [
                    (pygame.Rect(14, 424, 88, 44), "< PREV", "gallery_step", -1),
                    (pygame.Rect(108, 424, 88, 44), "NEXT >", "gallery_step", 1),
                    (pygame.Rect(202, 424, 96, 44), "INFO", "gallery_toggle_info", None),
                    (pygame.Rect(304, 424, 108, 44), "DEVELOP", "gallery_replay_dev", None),
                    (pygame.Rect(418, 424, 102, 44), "DELETE", "gallery_ask_delete", None),
                    (pygame.Rect(526, 424, 100, 44), "GRID", "gallery_grid", None),
                ]
            else:
                btns = [
                    (pygame.Rect(14, 424, 104, 44), "< PREV", "gallery_step", -1),
                    (pygame.Rect(126, 424, 104, 44), "NEXT >", "gallery_step", 1),
                    (pygame.Rect(238, 424, 120, 44), "INFO", "gallery_toggle_info", None),
                    (pygame.Rect(366, 424, 128, 44), "DELETE", "gallery_ask_delete", None),
                    (pygame.Rect(502, 424, 124, 44), "GRID", "gallery_grid", None),
                ]
            for rect, lbl, act, pay in btns:
                sel = act == "gallery_toggle_info" and state.gallery_show_info
                fg = draw_panel(canvas, rect, palette=pal, state=self._btn_state(rect, state, selected=sel), radius=12)
                t = fonts.badge.render(lbl, True, fg)
                canvas.blit(t, t.get_rect(center=rect.center))
                hits.append(HitBox(rect, act, pay))

            if state.gallery_confirm_delete:
                dlg = pygame.Rect(140, 150, 360, 170)
                draw_alpha_rect(canvas, dlg, pal.scrim_rgba, radius=18)
                pygame.draw.rect(canvas, pal.border_bright, dlg, 1, border_radius=18)
                t1 = fonts.title.render("DELETE THIS PHOTO?", True, pal.fg)
                canvas.blit(t1, t1.get_rect(center=(dlg.centerx, dlg.y + 52)))
                r_no = pygame.Rect(dlg.x + 28, dlg.bottom - 62, 140, 44)
                r_yes = pygame.Rect(dlg.right - 168, dlg.bottom - 62, 140, 44)
                fg_n = draw_panel(canvas, r_no, palette=pal, state=self._btn_state(r_no, state), radius=12)
                fg_y = draw_panel(canvas, r_yes, palette=pal, state=self._btn_state(r_yes, state, selected=True), radius=12)
                canvas.blit(fonts.body_bold.render("CANCEL", True, fg_n), fonts.body_bold.render("CANCEL", True, fg_n).get_rect(center=r_no.center))
                canvas.blit(fonts.body_bold.render("DELETE", True, fg_y), fonts.body_bold.render("DELETE", True, fg_y).get_rect(center=r_yes.center))
                hits = [HitBox(r_no, "gallery_cancel_delete"), HitBox(r_yes, "gallery_confirm_delete")]
            return hits

        # Grid mode: 6 per page
        per_page = 6
        total_pages = max(1, (len(photos) + per_page - 1) // per_page)
        page = max(0, min(total_pages - 1, state.gallery_page))
        state.gallery_page = page

        r_prev = pygame.Rect(306, 10, 96, 38)
        r_next = pygame.Rect(410, 10, 96, 38)
        fg_p = draw_panel(canvas, r_prev, palette=pal, state=self._btn_state(r_prev, state, disabled=(page == 0)), radius=19)
        fg_n = draw_panel(canvas, r_next, palette=pal, state=self._btn_state(r_next, state, disabled=(page >= total_pages - 1)), radius=19)
        tp = fonts.badge.render("< PREV", True, fg_p)
        tn = fonts.badge.render("NEXT >", True, fg_n)
        canvas.blit(tp, tp.get_rect(center=r_prev.center))
        canvas.blit(tn, tn.get_rect(center=r_next.center))
        hits.append(HitBox(r_prev, "gallery_page", -1))
        hits.append(HitBox(r_next, "gallery_page", 1))

        start = page * per_page
        for i, rec in enumerate(photos[start : start + per_page]):
            abs_idx = start + i
            col = i % 3
            row = i // 3
            card = pygame.Rect(16 + col * 206, 60 + row * 204, 196, 192)
            is_sel = state.gallery_index == abs_idx
            fg = draw_panel(canvas, card, palette=pal, state=self._btn_state(card, state, selected=is_sel), radius=12)
            ts = self._load_thumb_surface(rec.thumb_path, (180, 134))
            if ts is not None:
                canvas.blit(ts, ts.get_rect(center=(card.centerx, card.y + 74)))
            sub_col = pal.selected_fg if is_sel else pal.text_sec
            canvas.blit(fonts.badge.render(rec.filename[-15:-4], True, fg), (card.x + 10, card.bottom - 44))
            pdef = self._preset_def(rec.look_id)
            badge = f"{pdef.short_label[:8]} · {rec.sync_status.upper()[:5]}"
            canvas.blit(fonts.readout_sm.render(badge, True, sub_col), (card.x + 10, card.bottom - 24))
            hits.append(HitBox(card, "gallery_open_idx", abs_idx))
        return hits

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
        canvas.blit(fonts.title.render("SETTINGS", True, pal.fg), (16, 16))
        r_back = pygame.Rect(520, 10, 106, 38)
        fg = draw_panel(canvas, r_back, palette=pal, state=self._btn_state(r_back, state), radius=19)
        t_b = fonts.body_bold.render("BACK", True, fg)
        canvas.blit(t_b, t_b.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "go_live"))

        wifi_lbl = f"ON ({stats.wifi_ssid or 'LINK'})" if stats.wifi_connected else "OFFLINE"
        disk_lbl = f"{stats.disk_free_mb / 1024.0:.1f} GB FREE"
        cur_p = self._preset_def(state.look_id)

        # (key, label, value_text_or_bool)
        items: list[tuple[str, str, str | bool]] = [
            ("theme", "Appearance Theme", f"{pal.mode.upper()} MODE"),
            ("date_stamp", "Date / Caption Stamp", state.date_stamp),
            ("frames", "Film & Card Frames", state.frames_enabled),
            ("artifacts", "Grain / Leaks / Chemistry", state.artifacts_enabled),
            ("pack_counter", "Instant Pack Counter (8/8)", state.pack_counter_enabled),
            ("image_size", "Image Resolution", state.image_size.upper()),
            ("save_dng", "Save RAW DNG", state.save_dng),
            ("save_orig", "Save Unfiltered Original", state.save_original),
            ("look", "Active Preset", cur_p.label),
            ("rotation", "Sensor Orientation", f"{state.rotation_deg} DEG"),
            ("calibration", "Flat-Field Calibration", state.calibration_enabled),
            ("sync", "Google Drive Sync", state.sync_enabled),
            ("wifi_info", "Wi-Fi Status", wifi_lbl),
            ("storage_info", "Storage Available", disk_lbl),
            ("shutdown", "Safe Power Off", "SHUTDOWN >"),
            ("about", f"About RetroCam v{self.cfg.app.version}", "PI 3B+ / OV5647"),
        ]

        per_page = 6
        max_scroll = max(0, len(items) - per_page)
        state.settings_scroll = max(0, min(max_scroll, state.settings_scroll))

        r_up = pygame.Rect(344, 10, 80, 38)
        r_dn = pygame.Rect(432, 10, 80, 38)
        fg_u = draw_panel(canvas, r_up, palette=pal, state=self._btn_state(r_up, state, disabled=(state.settings_scroll == 0)), radius=19)
        fg_d = draw_panel(canvas, r_dn, palette=pal, state=self._btn_state(r_dn, state, disabled=(state.settings_scroll >= max_scroll)), radius=19)
        tu = fonts.badge.render("UP", True, fg_u)
        td = fonts.badge.render("DOWN", True, fg_d)
        canvas.blit(tu, tu.get_rect(center=r_up.center))
        canvas.blit(td, td.get_rect(center=r_dn.center))
        hits.append(HitBox(r_up, "settings_scroll", -2))
        hits.append(HitBox(r_dn, "settings_scroll", 2))

        for row_i, (key, label, val) in enumerate(items[state.settings_scroll : state.settings_scroll + per_page]):
            abs_i = state.settings_scroll + row_i
            rr = pygame.Rect(16, 62 + row_i * 66, 608, 56)
            is_sel = state.settings_row == abs_i and not isinstance(val, bool)
            fg = draw_panel(canvas, rr, palette=pal, state=self._btn_state(rr, state, selected=is_sel), radius=12)
            canvas.blit(fonts.body_bold.render(label, True, fg), (rr.x + 16, rr.y + 18))
            if isinstance(val, bool):
                draw_toggle_switch(canvas, pygame.Rect(rr.right - 64, rr.y + 15, 48, 26), val, pal)
            else:
                vs = fonts.readout.render(val[:18], True, fg)
                canvas.blit(vs, (rr.right - vs.get_width() - 18, rr.y + 18))
            hits.append(HitBox(rr, "settings_activate", (key, abs_i)))

        if state.confirm_shutdown:
            dlg = pygame.Rect(130, 145, 380, 180)
            draw_alpha_rect(canvas, dlg, pal.scrim_rgba, radius=18)
            pygame.draw.rect(canvas, pal.border_bright, dlg, 1, border_radius=18)
            t1 = fonts.title.render("SAFE POWER OFF?", True, pal.fg)
            t2 = fonts.body.render("Flushes photos & sync DB before poweroff.", True, pal.text_sec)
            canvas.blit(t1, t1.get_rect(center=(dlg.centerx, dlg.y + 44)))
            canvas.blit(t2, t2.get_rect(center=(dlg.centerx, dlg.y + 82)))
            r_no = pygame.Rect(dlg.x + 26, dlg.bottom - 62, 150, 46)
            r_yes = pygame.Rect(dlg.right - 176, dlg.bottom - 62, 150, 46)
            fg_n = draw_panel(canvas, r_no, palette=pal, state=self._btn_state(r_no, state), radius=12)
            fg_y = draw_panel(canvas, r_yes, palette=pal, state=self._btn_state(r_yes, state, selected=True), radius=12)
            canvas.blit(fonts.body_bold.render("CANCEL", True, fg_n), fonts.body_bold.render("CANCEL", True, fg_n).get_rect(center=r_no.center))
            canvas.blit(fonts.body_bold.render("POWER OFF", True, fg_y), fonts.body_bold.render("POWER OFF", True, fg_y).get_rect(center=r_yes.center))
            hits = [HitBox(r_no, "shutdown_cancel"), HitBox(r_yes, "shutdown_confirm")]
        return hits

    def _render_error_screen(self, canvas: pygame.Surface, fonts: ThemeFonts, pal: UiPalette, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        box = pygame.Rect(70, 110, 500, 250)
        draw_panel(canvas, box, palette=pal, radius=20, border_width=1)
        draw_icon(canvas, "warn", box.centerx, box.y + 48, 34, pal.fg)
        t1 = fonts.title.render("CAMERA ATTENTION", True, pal.fg)
        canvas.blit(t1, t1.get_rect(center=(box.centerx, box.y + 98)))
        msg = state.fatal_error or "Camera unavailable. Check ribbon cable."
        t2 = fonts.body.render(msg[:46], True, pal.text_sec)
        canvas.blit(t2, t2.get_rect(center=(box.centerx, box.y + 138)))

        r_retry = pygame.Rect(box.x + 40, box.bottom - 66, 200, 48)
        r_set = pygame.Rect(box.right - 240, box.bottom - 66, 200, 48)
        fg_r = draw_panel(canvas, r_retry, palette=pal, state=self._btn_state(r_retry, state, selected=True), radius=14)
        fg_s = draw_panel(canvas, r_set, palette=pal, state=self._btn_state(r_set, state), radius=14)
        canvas.blit(fonts.body_bold.render("RETRY CAMERA", True, fg_r), fonts.body_bold.render("RETRY CAMERA", True, fg_r).get_rect(center=r_retry.center))
        canvas.blit(fonts.body_bold.render("SETTINGS", True, fg_s), fonts.body_bold.render("SETTINGS", True, fg_s).get_rect(center=r_set.center))
        hits.append(HitBox(r_retry, "retry_camera"))
        hits.append(HitBox(r_set, "open_settings"))
        return hits
