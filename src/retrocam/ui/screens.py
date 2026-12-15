"""Sony-style monochrome UI screens rendering onto a 640x480 logical Surface."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import numpy as np
from PIL import Image
import pygame

from retrocam.camera.controls import format_shutter_us
from retrocam.config.schema import RetroCamConfig
from retrocam.storage.db import PhotoRecord
from retrocam.system.monitor import SystemStats
from retrocam.ui.state import (
    AppScreen,
    LOOK_LABELS,
    METERING_LABELS,
    UiState,
)
from retrocam.ui.theme import (
    BAR_RGBA,
    BLACK,
    BORDER_BRIGHT,
    BORDER_DIM,
    BORDER_MID,
    HitBox,
    SCRIM_RGBA,
    SELECTED_BG,
    SELECTED_FG,
    SURFACE,
    SURFACE_ALT,
    TEXT_MUTED,
    TEXT_SEC,
    ThemeFonts,
    WHITE,
    draw_alpha_rect,
    draw_icon,
    draw_panel,
)


class UiRenderer:
    """Renders all 7 RetroCam screens and tracks hitboxes + thumbnail surface cache."""

    def __init__(self, cfg: RetroCamConfig) -> None:
        self.cfg = cfg
        self.fonts: ThemeFonts | None = None
        self._thumb_cache: dict[str, pygame.Surface] = {}
        self._full_cache: tuple[str, pygame.Surface] | None = None

    def _ensure_fonts(self) -> ThemeFonts:
        if self.fonts is None:
            self.fonts = ThemeFonts()
        return self.fonts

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
        hitboxes: list[HitBox] = []

        if state.screen in (AppScreen.GALLERY, AppScreen.SETTINGS, AppScreen.FULL_MENU, AppScreen.ERROR):
            canvas.fill(BLACK)
        else:
            self._blit_live_feed(canvas, live_frame, fonts, state.fatal_error)

        if state.screen == AppScreen.LIVE:
            hitboxes.extend(
                self._render_live_hud(
                    canvas, fonts, state, histogram, stats, sync_summary, latest_thumb_path, now_mono
                )
            )
        elif state.screen == AppScreen.CAPTURING:
            hitboxes.extend(self._render_capturing(canvas, fonts, state, now_mono))
        elif state.screen == AppScreen.QUICK_MENU:
            hitboxes.extend(self._render_quick_menu(canvas, fonts, state))
        elif state.screen == AppScreen.FULL_MENU:
            hitboxes.extend(self._render_full_menu(canvas, fonts, state))
        elif state.screen == AppScreen.MANUAL:
            hitboxes.extend(self._render_manual(canvas, fonts, state))
        elif state.screen == AppScreen.GALLERY:
            hitboxes.extend(self._render_gallery(canvas, fonts, state, photos))
        elif state.screen == AppScreen.SETTINGS:
            hitboxes.extend(self._render_settings(canvas, fonts, state, stats, sync_summary))
        elif state.screen == AppScreen.ERROR:
            hitboxes.extend(self._render_error_screen(canvas, fonts, state))

        # Non-fatal toast overlay on top
        toast = state.active_toast()
        if toast and state.screen != AppScreen.ERROR:
            t_rect = pygame.Rect(110, 52, 420, 34)
            pygame.draw.rect(canvas, WHITE, t_rect, border_radius=4)
            pygame.draw.rect(canvas, BLACK, t_rect.inflate(-4, -4), border_radius=3)
            txt_s = fonts.body_bold.render(toast[:44], True, WHITE)
            canvas.blit(txt_s, txt_s.get_rect(center=t_rect.center))

        return hitboxes

    def _blit_live_feed(
        self,
        canvas: pygame.Surface,
        live_frame: np.ndarray | None,
        fonts: ThemeFonts,
        cam_error: str | None,
    ) -> None:
        if live_frame is not None and live_frame.shape[:2] == (480, 640):
            surf = pygame.image.frombuffer(memoryview(live_frame), (640, 480), "RGB")
            canvas.blit(surf, (0, 0))
            return
        canvas.fill(BLACK)
        msg = cam_error or "INITIALIZING CAMERA..."
        box = pygame.Rect(120, 200, 400, 80)
        draw_panel(canvas, box, state="normal")
        t = fonts.body_bold.render(msg[:40], True, TEXT_SEC)
        canvas.blit(t, t.get_rect(center=box.center))

    def _render_live_hud(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        state: UiState,
        histogram: np.ndarray | None,
        stats: SystemStats,
        sync_summary: dict[str, int],
        latest_thumb_path: Path | None,
        now_mono: float,
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        if now_mono < state.shutter_flash_until:
            canvas.fill(BLACK)
            pygame.draw.rect(canvas, WHITE, (0, 0, 640, 480), 4)
            return hits

        # Top HUD bar
        draw_alpha_rect(canvas, pygame.Rect(0, 0, 640, 46), BAR_RGBA)

        mode_label = "MANUAL" if state.mode == "manual" else (
            "AUTO" if state.scene_key == "auto" else state.scene_key.upper()[:8]
        )
        r_mode = pygame.Rect(8, 6, 108, 34)
        fg = draw_panel(canvas, r_mode, state=self._btn_state(r_mode, state, selected=(state.mode != "auto")))
        canvas.blit(fonts.badge.render(mode_label, True, fg), (r_mode.x + 10, r_mode.y + 9))
        hits.append(HitBox(r_mode, "open_mode"))

        r_look = pygame.Rect(122, 6, 98, 34)
        look_txt = LOOK_LABELS.get(state.look_id, state.look_id.upper()[:8])
        fg = draw_panel(canvas, r_look, state=self._btn_state(r_look, state, selected=(state.look_id != "none")))
        canvas.blit(fonts.badge.render(look_txt, True, fg), (r_look.x + 8, r_look.y + 9))
        hits.append(HitBox(r_look, "cycle_look"))

        r_zoom = pygame.Rect(226, 6, 52, 34)
        fg = draw_panel(canvas, r_zoom, state=self._btn_state(r_zoom, state, selected=(state.zoom > 1.01)))
        canvas.blit(fonts.badge.render(f"{state.zoom:.0f}x", True, fg), (r_zoom.x + 14, r_zoom.y + 9))
        hits.append(HitBox(r_zoom, "cycle_zoom"))

        r_tmr = pygame.Rect(284, 6, 64, 34)
        fg = draw_panel(canvas, r_tmr, state=self._btn_state(r_tmr, state, selected=(state.timer_sec > 0)))
        draw_icon(canvas, "timer", r_tmr.x + 14, r_tmr.centery, 14, fg)
        tmr_lbl = f"{state.timer_sec}s" if state.timer_sec > 0 else "OFF"
        canvas.blit(fonts.badge.render(tmr_lbl, True, fg), (r_tmr.x + 26, r_tmr.y + 9))
        hits.append(HitBox(r_tmr, "cycle_timer"))

        # System & Sync telemetry strip on top-right
        disk_gb = stats.disk_free_mb / 1024.0
        disk_txt = "LOW!" if stats.disk_low else f"{disk_gb:.1f}G"
        q_pending = sync_summary.get("pending", 0) + sync_summary.get("failed", 0) + sync_summary.get("uploading", 0)
        sync_txt = f"Q:{q_pending}" if (state.sync_enabled and q_pending > 0) else ("SYNC" if state.sync_enabled else "LOC")
        temp_txt = f"{int(round(stats.cpu_temp_c))}C" if stats.cpu_temp_c is not None else "--C"

        status_x = 356
        if state.processing_pending > 0:
            proc_r = pygame.Rect(status_x, 8, 72, 30)
            draw_panel(canvas, proc_r, state="selected")
            canvas.blit(fonts.badge.render(f"PROC {state.processing_pending}", True, BLACK), (proc_r.x + 6, proc_r.y + 7))
        else:
            info_line = f"{disk_txt} {sync_txt} {temp_txt}"
            canvas.blit(fonts.readout_sm.render(info_line, True, TEXT_SEC), (status_x, 14))

        if stats.undervoltage_now or stats.throttled_now or not stats.clock_synced:
            draw_icon(canvas, "warn", 576, 23, 14, WHITE)

        r_set = pygame.Rect(592, 6, 40, 34)
        fg = draw_panel(canvas, r_set, state=self._btn_state(r_set, state))
        draw_icon(canvas, "settings", r_set.centerx, r_set.centery, 16, fg)
        hits.append(HitBox(r_set, "open_settings"))

        # Subtle center framing reticle
        pygame.draw.line(canvas, (220, 220, 220), (312, 240), (328, 240), 1)
        pygame.draw.line(canvas, (220, 220, 220), (320, 232), (320, 248), 1)

        # Bottom Sony-style readout + controls bar
        draw_alpha_rect(canvas, pygame.Rect(0, 412, 640, 68), BAR_RGBA)
        iso_disp = state.iso if state.mode == "manual" else state.live_iso
        shut_disp = format_shutter_us(state.shutter_us if state.mode == "manual" else state.live_shutter_us)
        ev_disp = f"{state.ev:+.1f}"
        wb_disp = f"{state.wb_kelvin}K" if state.wb_kelvin else state.wb_preset.upper()[:4]

        pills = [
            (pygame.Rect(8, 420, 64, 52), "ISO", str(iso_disp), 1),
            (pygame.Rect(76, 420, 74, 52), "SHUT", shut_disp, 0),
            (pygame.Rect(154, 420, 56, 52), "EV", ev_disp, 2),
            (pygame.Rect(214, 420, 64, 52), "WB", wb_disp, 3),
        ]
        for rect, lbl, val, dial_idx in pills:
            fg = draw_panel(canvas, rect, state=self._btn_state(rect, state))
            canvas.blit(fonts.readout_sm.render(lbl, True, TEXT_MUTED), (rect.x + 6, rect.y + 4))
            canvas.blit(fonts.readout.render(val[:6], True, fg), (rect.x + 6, rect.y + 24))
            hits.append(HitBox(rect, "open_manual_dial", dial_idx))

        # Live 64-bin luminance histogram
        h_rect = pygame.Rect(284, 422, 110, 48)
        draw_panel(canvas, h_rect, state="normal")
        if histogram is not None and len(histogram) >= 32:
            step = max(1, len(histogram) // 48)
            bars = histogram[::step][:48]
            bx0 = h_rect.x + 6
            by_base = h_rect.bottom - 5
            for i, norm_v in enumerate(bars):
                bh = max(1, int(round(float(norm_v) * 34)))
                pygame.draw.line(canvas, WHITE, (bx0 + i * 2, by_base), (bx0 + i * 2, by_base - bh), 1)

        # Fn Quick Menu
        r_fn = pygame.Rect(400, 420, 58, 52)
        fg = draw_panel(canvas, r_fn, state=self._btn_state(r_fn, state))
        canvas.blit(fonts.title.render("Fn", True, fg), (r_fn.x + 14, r_fn.y + 13))
        hits.append(HitBox(r_fn, "open_quick"))

        # Gallery thumbnail preview button
        r_gal = pygame.Rect(464, 420, 64, 52)
        fg = draw_panel(canvas, r_gal, state=self._btn_state(r_gal, state))
        thumb_surf = self._load_thumb_surface(str(latest_thumb_path), (58, 44)) if latest_thumb_path else None
        if thumb_surf is not None:
            canvas.blit(thumb_surf, thumb_surf.get_rect(center=r_gal.center))
            pygame.draw.rect(canvas, WHITE, r_gal, 1, border_radius=4)
        else:
            draw_icon(canvas, "gallery", r_gal.centerx, r_gal.centery, 20, fg)
        hits.append(HitBox(r_gal, "open_gallery"))

        # Primary Shutter Button
        r_shut = pygame.Rect(534, 416, 98, 58)
        fg = draw_panel(canvas, r_shut, state=self._btn_state(r_shut, state, selected=True), radius=8)
        draw_icon(canvas, "shutter", r_shut.x + 28, r_shut.centery, 30, fg)
        b_lbl = f"x{state.burst_count}" if state.burst_count > 1 else "SHOT"
        canvas.blit(fonts.badge.render(b_lbl, True, fg), (r_shut.x + 50, r_shut.y + 20))
        hits.append(HitBox(r_shut, "shutter"))
        return hits

    def _render_capturing(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        state: UiState,
        now_mono: float,
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        if now_mono < state.shutter_flash_until:
            canvas.fill(BLACK)
            pygame.draw.rect(canvas, WHITE, (0, 0, 640, 480), 4)
            return hits

        card = pygame.Rect(190, 110, 260, 240)
        draw_alpha_rect(canvas, card, SCRIM_RGBA)
        pygame.draw.rect(canvas, WHITE, card, 2, border_radius=6)
        if state.countdown_active:
            lbl = str(max(1, state.countdown_remaining))
            num = fonts.countdown.render(lbl, True, WHITE)
            canvas.blit(num, num.get_rect(center=(card.centerx, card.y + 92)))
            sub = fonts.body.render("SELF-TIMER", True, TEXT_SEC)
            canvas.blit(sub, sub.get_rect(center=(card.centerx, card.y + 158)))
            r_cancel = pygame.Rect(card.x + 40, card.bottom - 56, 180, 44)
            fg = draw_panel(canvas, r_cancel, state=self._btn_state(r_cancel, state))
            t = fonts.body_bold.render("CANCEL", True, fg)
            canvas.blit(t, t.get_rect(center=r_cancel.center))
            hits.append(HitBox(r_cancel, "cancel_capture"))
        else:
            txt = f"CAPTURING ({max(1, state.burst_remaining)})" if state.burst_count > 1 else "CAPTURING..."
            t = fonts.title.render(txt, True, WHITE)
            canvas.blit(t, t.get_rect(center=card.center))
        return hits

    def _render_quick_menu(self, canvas: pygame.Surface, fonts: ThemeFonts, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        panel = pygame.Rect(12, 54, 616, 366)
        draw_alpha_rect(canvas, panel, SCRIM_RGBA)
        pygame.draw.rect(canvas, BORDER_MID, panel, 2, border_radius=6)

        canvas.blit(fonts.title.render("QUICK MENU (Fn)", True, WHITE), (28, 68))
        r_back = pygame.Rect(516, 62, 100, 38)
        fg = draw_panel(canvas, r_back, state=self._btn_state(r_back, state))
        t_b = fonts.body_bold.render("BACK", True, fg)
        canvas.blit(t_b, t_b.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "go_live"))

        mode_val = "MANUAL" if state.mode == "manual" else state.scene_key.upper()
        wb_val = f"{state.wb_kelvin}K" if state.wb_kelvin else state.wb_preset.upper()
        tiles = [
            ("MODE / SCENE", mode_val, "quick_tile", 0),
            ("LOOK", LOOK_LABELS.get(state.look_id, state.look_id.upper()), "quick_tile", 1),
            ("STRENGTH", f"{int(round(state.look_strength * 100))}%", "quick_tile", 2),
            ("TIMER", f"{state.timer_sec}s" if state.timer_sec else "OFF", "quick_tile", 3),
            ("BURST", f"{state.burst_count} SHOT" if state.burst_count == 1 else f"{state.burst_count} SHOTS", "quick_tile", 4),
            ("ZOOM", f"{state.zoom:.0f}x", "quick_tile", 5),
            ("WHITE BAL", wb_val, "quick_tile", 6),
            ("FULL MENU", "OPEN >", "open_full_menu", 7),
        ]
        for idx, (title, val, action, payload) in enumerate(tiles):
            col = idx % 4
            row = idx // 4
            rect = pygame.Rect(24 + col * 150, 118 + row * 142, 142, 128)
            is_sel = state.quick_focus == idx
            fg = draw_panel(canvas, rect, state=self._btn_state(rect, state, selected=is_sel), radius=6)
            sub_col = BLACK if is_sel else TEXT_SEC
            canvas.blit(fonts.badge.render(title, True, sub_col), (rect.x + 10, rect.y + 14))
            val_surf = fonts.title.render(val[:9], True, fg)
            canvas.blit(val_surf, (rect.x + 10, rect.y + 56))
            hits.append(HitBox(rect, action, payload))
        return hits

    def _render_full_menu(self, canvas: pygame.Surface, fonts: ThemeFonts, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        canvas.blit(fonts.title.render("CAMERA MENU", True, WHITE), (16, 14))
        r_back = pygame.Rect(524, 8, 104, 40)
        fg = draw_panel(canvas, r_back, state=self._btn_state(r_back, state))
        t_b = fonts.body_bold.render("BACK", True, fg)
        canvas.blit(t_b, t_b.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "go_live"))

        tabs = ["SHOOT", "EXPOSURE", "LOOKS", "SYSTEM"]
        for i, tab_name in enumerate(tabs):
            tr = pygame.Rect(12, 62 + i * 96, 136, 86)
            fg = draw_panel(canvas, tr, state=self._btn_state(tr, state, selected=(state.menu_tab == i)))
            ts = fonts.body_bold.render(tab_name, True, fg)
            canvas.blit(ts, ts.get_rect(center=tr.center))
            hits.append(HitBox(tr, "menu_tab", i))

        rows = self._menu_rows_for_tab(state)
        for idx, (row_key, label, val_str) in enumerate(rows[:6]):
            rr = pygame.Rect(162, 62 + idx * 66, 466, 56)
            is_sel = state.menu_row == idx
            fg = draw_panel(canvas, rr, state=self._btn_state(rr, state, selected=is_sel))
            canvas.blit(fonts.body_bold.render(label, True, fg), (rr.x + 14, rr.y + 16))
            v_s = fonts.readout.render(val_str[:12], True, fg)
            canvas.blit(v_s, (rr.right - v_s.get_width() - 56, rr.y + 16))

            r_dec = pygame.Rect(rr.right - 156, rr.y + 6, 44, 44)
            r_inc = pygame.Rect(rr.right - 50, rr.y + 6, 44, 44)
            fg_d = draw_panel(canvas, r_dec, state=self._btn_state(r_dec, state))
            fg_i = draw_panel(canvas, r_inc, state=self._btn_state(r_inc, state))
            canvas.blit(fonts.title.render("<", True, fg_d), (r_dec.x + 14, r_dec.y + 8))
            canvas.blit(fonts.title.render(">", True, fg_i), (r_inc.x + 14, r_inc.y + 8))
            hits.append(HitBox(r_dec, "menu_adj", (row_key, -1, idx)))
            hits.append(HitBox(r_inc, "menu_adj", (row_key, 1, idx)))
            hits.append(HitBox(pygame.Rect(rr.x, rr.y, rr.width - 160, rr.height), "menu_select", idx))
        return hits

    def _menu_rows_for_tab(self, state: UiState) -> list[tuple[str, str, str]]:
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
                ("shutter", "Shutter (Manual)", format_shutter_us(state.shutter_us)),
                ("iso", "ISO (Manual)", str(state.iso)),
                ("ev", "Exposure Comp", f"{state.ev:+.1f}"),
                ("wb", "White Balance", f"{state.wb_kelvin}K" if state.wb_kelvin else state.wb_preset.upper()),
                ("metering", "Metering", METERING_LABELS.get(state.metering_mode, "CTR")),
                ("sharpen", "Mild Sharpen", "ON" if state.mild_sharpen else "OFF"),
            ]
        if state.menu_tab == 2:
            return [
                ("look", "Film / Look", LOOK_LABELS.get(state.look_id, state.look_id.upper())),
                ("look_strength", "Look Strength", f"{int(round(state.look_strength * 100))}%"),
                ("polaroid_frame", "Polaroid Frame", "ON" if state.polaroid_frame else "OFF"),
                ("live_preview", "Live Preview", "ON" if state.live_look_preview else "OFF"),
                ("date_stamp", "Date Stamp", "ON" if state.date_stamp else "OFF"),
                ("save_orig", "Keep Original", "ON" if state.save_original else "OFF"),
            ]
        return [
            ("rotation", "Sensor Flip 180", "180" if state.rotation_deg == 180 else "0"),
            ("calibration", "Flat-Field Cal", "ON" if state.calibration_enabled else "OFF"),
            ("sync", "Drive Cloud Sync", "ON" if state.sync_enabled else "OFF"),
            ("open_settings", "All Settings", "OPEN >"),
        ]

    def _render_manual(self, canvas: pygame.Surface, fonts: ThemeFonts, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        dock = pygame.Rect(0, 320, 640, 160)
        draw_alpha_rect(canvas, dock, BAR_RGBA)
        pygame.draw.line(canvas, BORDER_MID, (0, 320), (640, 320), 1)

        canvas.blit(fonts.badge.render("MANUAL DIALS  •  WHEEL OR +/-", True, TEXT_SEC), (12, 334))

        r_auto = pygame.Rect(334, 326, 92, 36)
        fg = draw_panel(canvas, r_auto, state=self._btn_state(r_auto, state))
        t_a = fonts.badge.render("TO AUTO", True, fg)
        canvas.blit(t_a, t_a.get_rect(center=r_auto.center))
        hits.append(HitBox(r_auto, "set_auto"))

        r_shot = pygame.Rect(434, 326, 94, 36)
        fg = draw_panel(canvas, r_shot, state=self._btn_state(r_shot, state, selected=True))
        t_sh = fonts.badge.render("SHUTTER", True, fg)
        canvas.blit(t_sh, t_sh.get_rect(center=r_shot.center))
        hits.append(HitBox(r_shot, "shutter"))

        r_done = pygame.Rect(536, 326, 94, 36)
        fg = draw_panel(canvas, r_done, state=self._btn_state(r_done, state))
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
            dr = pygame.Rect(10 + idx * 125, 370, 118, 102)
            is_sel = state.manual_dial == idx
            fg = draw_panel(canvas, dr, state=self._btn_state(dr, state, selected=is_sel), radius=6)
            sub_col = BLACK if is_sel else TEXT_MUTED
            canvas.blit(fonts.badge.render(name, True, sub_col), (dr.x + 10, dr.y + 8))
            canvas.blit(fonts.readout.render(val[:7], True, fg), (dr.x + 10, dr.y + 34))

            # Explicit - / + tap buttons inside bottom of each dial
            r_m = pygame.Rect(dr.x + 8, dr.bottom - 34, 46, 28)
            r_p = pygame.Rect(dr.right - 54, dr.bottom - 34, 46, 28)
            fg_m = draw_panel(canvas, r_m, state="normal" if is_sel else self._btn_state(r_m, state))
            fg_p = draw_panel(canvas, r_p, state="normal" if is_sel else self._btn_state(r_p, state))
            canvas.blit(fonts.body_bold.render("-", True, fg_m), (r_m.centerx - 4, r_m.y + 3))
            canvas.blit(fonts.body_bold.render("+", True, fg_p), (r_p.centerx - 5, r_p.y + 3))
            hits.append(HitBox(r_m, "manual_adj", (idx, -1)))
            hits.append(HitBox(r_p, "manual_adj", (idx, 1)))
            hits.append(HitBox(pygame.Rect(dr.x, dr.y, dr.width, dr.height - 36), "manual_select", idx))
        return hits

    def _render_gallery(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        state: UiState,
        photos: list[PhotoRecord],
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        canvas.blit(fonts.title.render(f"GALLERY ({len(photos)})", True, WHITE), (14, 14))

        r_back = pygame.Rect(524, 8, 104, 40)
        fg = draw_panel(canvas, r_back, state=self._btn_state(r_back, state))
        t_b = fonts.body_bold.render("BACK", True, fg)
        canvas.blit(t_b, t_b.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "gallery_back"))

        if not photos:
            box = pygame.Rect(140, 180, 360, 100)
            draw_panel(canvas, box, state="normal")
            t = fonts.body_bold.render("NO PHOTOS SAVED YET", True, TEXT_SEC)
            canvas.blit(t, t.get_rect(center=box.center))
            return hits

        if state.gallery_fullscreen:
            idx = max(0, min(len(photos) - 1, state.gallery_index))
            rec = photos[idx]
            full_surf = self._load_full_surface(rec.abs_path, (540, 360))
            frame_rect = pygame.Rect(50, 56, 540, 360)
            pygame.draw.rect(canvas, SURFACE, frame_rect)
            if full_surf is not None:
                canvas.blit(full_surf, full_surf.get_rect(center=frame_rect.center))
            pygame.draw.rect(canvas, BORDER_MID, frame_rect, 1)

            if state.gallery_show_info:
                info_r = pygame.Rect(64, 304, 512, 104)
                draw_alpha_rect(canvas, info_r, SCRIM_RGBA)
                pygame.draw.rect(canvas, WHITE, info_r, 1)
                l1 = f"{rec.filename}  {rec.width}x{rec.height}  {rec.size_bytes // 1024}KB"
                l2 = f"SCENE:{rec.scene_mode.upper()} LOOK:{rec.look_id.upper()} ISO:{rec.iso} {format_shutter_us(rec.shutter_us)}"
                l3 = f"SYNC:{rec.sync_status.upper()}  CLK:{'UNSYNCED' if rec.clock_unsynced else 'OK'}  {rec.captured_at[:19]}"
                canvas.blit(fonts.badge.render(l1[:56], True, WHITE), (info_r.x + 10, info_r.y + 10))
                canvas.blit(fonts.badge.render(l2[:56], True, TEXT_SEC), (info_r.x + 10, info_r.y + 38))
                canvas.blit(fonts.badge.render(l3[:56], True, TEXT_SEC), (info_r.x + 10, info_r.y + 66))

            btns = [
                (pygame.Rect(14, 424, 96, 46), "< PREV", "gallery_step", -1),
                (pygame.Rect(118, 424, 96, 46), "NEXT >", "gallery_step", 1),
                (pygame.Rect(222, 424, 110, 46), "INFO", "gallery_toggle_info", None),
                (pygame.Rect(340, 424, 130, 46), "DELETE", "gallery_ask_delete", None),
                (pygame.Rect(478, 424, 148, 46), "GRID", "gallery_grid", None),
            ]
            for rect, lbl, act, pay in btns:
                fg = draw_panel(canvas, rect, state=self._btn_state(rect, state, selected=(act == "gallery_toggle_info" and state.gallery_show_info)))
                t = fonts.body_bold.render(lbl, True, fg)
                canvas.blit(t, t.get_rect(center=rect.center))
                hits.append(HitBox(rect, act, pay))

            if state.gallery_confirm_delete:
                dlg = pygame.Rect(140, 150, 360, 170)
                draw_alpha_rect(canvas, dlg, (0, 0, 0, 235))
                pygame.draw.rect(canvas, WHITE, dlg, 2, border_radius=6)
                t1 = fonts.title.render("DELETE THIS PHOTO?", True, WHITE)
                canvas.blit(t1, t1.get_rect(center=(dlg.centerx, dlg.y + 48)))
                r_no = pygame.Rect(dlg.x + 28, dlg.bottom - 62, 140, 44)
                r_yes = pygame.Rect(dlg.right - 168, dlg.bottom - 62, 140, 44)
                fg_n = draw_panel(canvas, r_no, state=self._btn_state(r_no, state))
                fg_y = draw_panel(canvas, r_yes, state=self._btn_state(r_yes, state, selected=True))
                canvas.blit(fonts.body_bold.render("CANCEL", True, fg_n), fonts.body_bold.render("CANCEL", True, fg_n).get_rect(center=r_no.center))
                canvas.blit(fonts.body_bold.render("DELETE", True, fg_y), fonts.body_bold.render("DELETE", True, fg_y).get_rect(center=r_yes.center))
                hits = [HitBox(r_no, "gallery_cancel_delete"), HitBox(r_yes, "gallery_confirm_delete")]
            return hits

        # Grid mode: 6 per page
        per_page = 6
        total_pages = max(1, (len(photos) + per_page - 1) // per_page)
        page = max(0, min(total_pages - 1, state.gallery_page))
        state.gallery_page = page

        r_prev = pygame.Rect(306, 8, 98, 40)
        r_next = pygame.Rect(412, 8, 98, 40)
        fg_p = draw_panel(canvas, r_prev, state=self._btn_state(r_prev, state, disabled=(page == 0)))
        fg_n = draw_panel(canvas, r_next, state=self._btn_state(r_next, state, disabled=(page >= total_pages - 1)))
        canvas.blit(fonts.badge.render("< PREV", True, fg_p), (r_prev.x + 18, r_prev.y + 12))
        canvas.blit(fonts.badge.render("NEXT >", True, fg_n), (r_next.x + 18, r_next.y + 12))
        hits.append(HitBox(r_prev, "gallery_page", -1))
        hits.append(HitBox(r_next, "gallery_page", 1))

        start = page * per_page
        for i, rec in enumerate(photos[start : start + per_page]):
            abs_idx = start + i
            col = i % 3
            row = i // 3
            card = pygame.Rect(16 + col * 206, 60 + row * 204, 196, 192)
            is_sel = state.gallery_index == abs_idx
            fg = draw_panel(canvas, card, state=self._btn_state(card, state, selected=is_sel), radius=4)
            ts = self._load_thumb_surface(rec.thumb_path, (184, 138))
            if ts is not None:
                canvas.blit(ts, ts.get_rect(center=(card.centerx, card.y + 76)))
            sub_col = BLACK if is_sel else TEXT_SEC
            canvas.blit(fonts.badge.render(rec.filename[-15:-4], True, fg), (card.x + 8, card.bottom - 42))
            look_lbl = LOOK_LABELS.get(rec.look_id, rec.look_id.upper())
            badge = f"{look_lbl[:8]} • {rec.sync_status.upper()[:5]}"
            canvas.blit(fonts.readout_sm.render(badge, True, sub_col), (card.x + 8, card.bottom - 22))
            hits.append(HitBox(card, "gallery_open_idx", abs_idx))
        return hits

    def _render_settings(
        self,
        canvas: pygame.Surface,
        fonts: ThemeFonts,
        state: UiState,
        stats: SystemStats,
        sync_summary: dict[str, int],
    ) -> list[HitBox]:
        hits: list[HitBox] = []
        canvas.blit(fonts.title.render("SETTINGS", True, WHITE), (16, 14))
        r_back = pygame.Rect(524, 8, 104, 40)
        fg = draw_panel(canvas, r_back, state=self._btn_state(r_back, state))
        t_b = fonts.body_bold.render("BACK", True, fg)
        canvas.blit(t_b, t_b.get_rect(center=r_back.center))
        hits.append(HitBox(r_back, "go_live"))

        wifi_lbl = f"ON ({stats.wifi_ssid or 'LINK'})" if stats.wifi_connected else "OFFLINE"
        disk_lbl = f"{stats.disk_free_mb / 1024.0:.1f} GB FREE"
        items = [
            ("date_stamp", "Date Stamp (Digicam/Pola)", "ON" if state.date_stamp else "OFF"),
            ("image_size", "Image Resolution", state.image_size.upper()),
            ("save_dng", "Save RAW DNG", "ON" if state.save_dng else "OFF"),
            ("save_orig", "Save Unfiltered Orig", "ON" if state.save_original else "OFF"),
            ("look", "Default Look", LOOK_LABELS.get(state.look_id, state.look_id.upper())),
            ("rotation", "Sensor Orientation", f"{state.rotation_deg} DEG"),
            ("calibration", "Flat-Field Calibration", "ON" if state.calibration_enabled else "OFF"),
            ("sync", "Google Drive Sync", "ON" if state.sync_enabled else "OFF"),
            ("wifi_info", "Wi-Fi Status", wifi_lbl),
            ("storage_info", "Storage Available", disk_lbl),
            ("shutdown", "Safe Power Off", "SHUTDOWN >"),
            ("about", f"About RetroCam v{self.cfg.app.version}", "PI 3B+ / OV5647"),
        ]

        per_page = 6
        max_scroll = max(0, len(items) - per_page)
        state.settings_scroll = max(0, min(max_scroll, state.settings_scroll))

        r_up = pygame.Rect(340, 8, 84, 40)
        r_dn = pygame.Rect(432, 8, 84, 40)
        fg_u = draw_panel(canvas, r_up, state=self._btn_state(r_up, state, disabled=(state.settings_scroll == 0)))
        fg_d = draw_panel(canvas, r_dn, state=self._btn_state(r_dn, state, disabled=(state.settings_scroll >= max_scroll)))
        canvas.blit(fonts.badge.render("UP", True, fg_u), (r_up.x + 30, r_up.y + 12))
        canvas.blit(fonts.badge.render("DOWN", True, fg_d), (r_dn.x + 20, r_dn.y + 12))
        hits.append(HitBox(r_up, "settings_scroll", -1))
        hits.append(HitBox(r_dn, "settings_scroll", 1))

        for row_i, (key, label, val) in enumerate(items[state.settings_scroll : state.settings_scroll + per_page]):
            abs_i = state.settings_scroll + row_i
            rr = pygame.Rect(16, 62 + row_i * 66, 608, 56)
            is_sel = state.settings_row == abs_i
            fg = draw_panel(canvas, rr, state=self._btn_state(rr, state, selected=is_sel))
            canvas.blit(fonts.body_bold.render(label, True, fg), (rr.x + 14, rr.y + 16))
            vs = fonts.readout.render(val[:18], True, fg)
            canvas.blit(vs, (rr.right - vs.get_width() - 16, rr.y + 16))
            hits.append(HitBox(rr, "settings_activate", (key, abs_i)))

        if state.confirm_shutdown:
            dlg = pygame.Rect(130, 145, 380, 180)
            draw_alpha_rect(canvas, dlg, (0, 0, 0, 240))
            pygame.draw.rect(canvas, WHITE, dlg, 2, border_radius=6)
            t1 = fonts.title.render("SAFE POWER OFF?", True, WHITE)
            t2 = fonts.body.render("Flushes photos & sync DB before poweroff.", True, TEXT_SEC)
            canvas.blit(t1, t1.get_rect(center=(dlg.centerx, dlg.y + 44)))
            canvas.blit(t2, t2.get_rect(center=(dlg.centerx, dlg.y + 82)))
            r_no = pygame.Rect(dlg.x + 26, dlg.bottom - 62, 150, 46)
            r_yes = pygame.Rect(dlg.right - 176, dlg.bottom - 62, 150, 46)
            fg_n = draw_panel(canvas, r_no, state=self._btn_state(r_no, state))
            fg_y = draw_panel(canvas, r_yes, state=self._btn_state(r_yes, state, selected=True))
            canvas.blit(fonts.body_bold.render("CANCEL", True, fg_n), fonts.body_bold.render("CANCEL", True, fg_n).get_rect(center=r_no.center))
            canvas.blit(fonts.body_bold.render("POWER OFF", True, fg_y), fonts.body_bold.render("POWER OFF", True, fg_y).get_rect(center=r_yes.center))
            hits = [HitBox(r_no, "shutdown_cancel"), HitBox(r_yes, "shutdown_confirm")]
        return hits

    def _render_error_screen(self, canvas: pygame.Surface, fonts: ThemeFonts, state: UiState) -> list[HitBox]:
        hits: list[HitBox] = []
        box = pygame.Rect(70, 110, 500, 250)
        draw_panel(canvas, box, state="normal", border_width=2)
        draw_icon(canvas, "warn", box.centerx, box.y + 46, 32, WHITE)
        t1 = fonts.title.render("CAMERA ATTENTION", True, WHITE)
        canvas.blit(t1, t1.get_rect(center=(box.centerx, box.y + 94)))
        msg = state.fatal_error or "Camera unavailable. Check ribbon cable."
        t2 = fonts.body.render(msg[:46], True, TEXT_SEC)
        canvas.blit(t2, t2.get_rect(center=(box.centerx, box.y + 136)))

        r_retry = pygame.Rect(box.x + 40, box.bottom - 66, 200, 48)
        r_set = pygame.Rect(box.right - 240, box.bottom - 66, 200, 48)
        fg_r = draw_panel(canvas, r_retry, state=self._btn_state(r_retry, state, selected=True))
        fg_s = draw_panel(canvas, r_set, state=self._btn_state(r_set, state))
        canvas.blit(fonts.body_bold.render("RETRY CAMERA", True, fg_r), fonts.body_bold.render("RETRY CAMERA", True, fg_r).get_rect(center=r_retry.center))
        canvas.blit(fonts.body_bold.render("SETTINGS", True, fg_s), fonts.body_bold.render("SETTINGS", True, fg_s).get_rect(center=r_set.center))
        hits.append(HitBox(r_retry, "retry_camera"))
        hits.append(HitBox(r_set, "open_settings"))
        return hits
