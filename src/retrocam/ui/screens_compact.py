"""RetroCam screens for the 480x320 (3:2) Waveshare 3.5" SPI panel.

Same monochrome design and drawing helpers as the 640x480 HDMI screens in
``retrocam.ui.screens`` (it subclasses ``UiRenderer``), re-laid out for a small
resistive touch screen:

* The live view keeps the HDMI layout: the 4:3 frame at full height (428x320, centred),
  the chip bar along the top (mode, look, zoom, timer, flash, status, settings), the deck
  along the bottom (ISO / SHUTTER / EV / WB, histogram, Quick, Looks, gallery) and the
  shutter floating on the right edge. Hit zones are at least 46 px; buttons invert while pressed.
* Menus, Looks, gallery and settings use the HDMI designs re-spaced for 480x320.
* No drag sliders anywhere: every value has tap - / + buttons.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pygame

from retrocam.camera.controls import format_shutter_us
from retrocam.storage.db import PhotoRecord
from retrocam.system.monitor import SystemStats
from retrocam.ui.screens import (
    UiRenderer,
    _fmt_captured,
    _GROUP_NAMES,
    _on_off,
    _scene_label,
    _wb_label,
    develop_veil,
)
from retrocam.ui.state import AppScreen, METERING_LABELS, PRESET_GROUPS, UiState
from retrocam.ui.theme import (
    _MONO_BOLD,
    _SANS_BOLD,
    _SANS_MED,
    _SANS_REG,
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
    draw_toggle_switch,
    draw_vgradient,
    fit_text,
    get_palette,
    render_text,
    text_width,
)

W, H = 480, 320
TOP_H = 46                                 # live view: top chip bar hit height
DECK_H = 64                                # live view: bottom deck height
PV = pygame.Rect(26, 0, 428, 320)         # 4:3 live view, full height, centred (26 px black side bars)
HDR = 44                                  # header height on full screens
M = 8                                     # outer margin
BTN = 40                                  # header button size (touch target)
CARD_THUMB = (112, 74)


class CompactFonts(ThemeFonts):
    """The HDMI type scale with the smallest sizes bumped: a 3.5" panel is ~165 ppi."""

    def __init__(self) -> None:
        super().__init__()
        self.micro = self._load(_SANS_BOLD, 11, bold=True)
        self.caption = self._load(_SANS_REG, 13, bold=False)
        self.badge = self._load(_SANS_BOLD, 13, bold=True)
        self.body = self._load(_SANS_MED, 15, bold=False)
        self.body_bold = self._load(_SANS_BOLD, 15, bold=True)
        self.card_title = self._load(_SANS_BOLD, 14, bold=True)
        self.card_title_sm = self._load(_SANS_BOLD, 13, bold=True)
        self.readout = self._load(_MONO_BOLD, 17, bold=True)


class CompactUiRenderer(UiRenderer):
    """480x320 layouts for the SPI touch screen."""

    canvas_size = (W, H)

    # ------------------------------------------------------------------ shared pieces

    def _ensure_fonts(self) -> ThemeFonts:  # type: ignore[override]
        if self.fonts is None:
            self.fonts = CompactFonts()
        return self.fonts

    def _pressed(self, rect: pygame.Rect, state: UiState) -> bool:
        return self._hover(rect, state)

    def _hud_text(self, canvas, font, text, pos_key: str, pos, *, color=(255, 255, 255), max_w=None) -> pygame.Rect:
        """Thin white text with a 1 px shadow so it reads over any photo."""
        if max_w is not None:
            text = fit_text(font, text, max_w)
        sh = render_text(font, text, (0, 0, 0))
        fg = render_text(font, text, color)
        r = fg.get_rect(**{pos_key: pos})
        canvas.blit(sh, r.move(1, 1))
        canvas.blit(fg, r)
        return r

    def _header(self, canvas, fonts, pal, title, subtitle=None, *, max_w: int = 240) -> None:  # type: ignore[override]
        r = blit_text(canvas, fonts.title, title, pal.fg, midleft=(M + 4, HDR // 2), max_w=max_w)
        if subtitle:
            blit_text(canvas, fonts.caption, subtitle, pal.text_muted, midleft=(r.right + 8, HDR // 2 + 1),
                      max_w=max(0, max_w - r.width - 8))
        draw_hairline(canvas, pal, 0, W, HDR)

    def _hbtn(self, canvas, fonts, pal, state, rect, label=None, *, icon=None, primary=False, selected=False,
              disabled=False) -> None:
        pressed = self._pressed(rect, state) and not disabled
        if primary and pressed:  # a filled button shows its press by going hollow
            primary, selected = False, False
        elif pressed:
            selected = True
        draw_button(canvas, rect, pal, fonts.badge, label, icon=icon, icon_size=16,
                    variant="primary" if primary else "secondary",
                    selected=selected, disabled=disabled, hover=False, radius=R_MD)

    def _back(self, canvas, fonts, pal, state, action: str, hits: list[HitBox], label: str = "Back") -> pygame.Rect:
        r = pygame.Rect(W - M - 76, 2, 76, BTN)
        self._hbtn(canvas, fonts, pal, state, r, label, icon="chevron_l")
        hits.append(HitBox(r, action))
        return r

    def _dialog(self, canvas, fonts, pal, state, *, icon, title, body, cancel, confirm) -> list[HitBox]:  # type: ignore[override]
        draw_scrim(canvas, pal)
        dlg = pygame.Rect(0, 0, 300, 200)
        dlg.center = (W // 2, H // 2)
        draw_rrect(canvas, dlg, pal.surface, radius=16, border=pal.border_dim)
        draw_circle(canvas, (dlg.centerx, dlg.y + 36), 18, pal.surface_alt)
        draw_icon(canvas, icon, dlg.centerx, dlg.y + 36, 18, pal.fg)
        blit_text(canvas, fonts.title, title, pal.fg, center=(dlg.centerx, dlg.y + 76), max_w=dlg.width - 32)
        blit_text(canvas, fonts.caption, body, pal.text_sec, center=(dlg.centerx, dlg.y + 102), max_w=dlg.width - 32)
        r_no = pygame.Rect(dlg.x + 16, dlg.bottom - 60, 126, 44)
        r_yes = pygame.Rect(dlg.right - 142, dlg.bottom - 60, 126, 44)
        self._hbtn(canvas, fonts, pal, state, r_no, cancel[0])
        self._hbtn(canvas, fonts, pal, state, r_yes, confirm[0], primary=True)
        return [HitBox(r_no, cancel[1]), HitBox(r_yes, confirm[1])]

    # ------------------------------------------------------------------ render

    def render(self, canvas, *, state, live_frame, histogram, stats, sync_summary, photos,
               latest_thumb_path, now_mono) -> list[HitBox]:
        fonts = self._ensure_fonts()
        pal = get_palette(state.theme_mode)
        hits: list[HitBox] = []
        camera_screens = (AppScreen.LIVE, AppScreen.CAPTURING, AppScreen.MANUAL)
        if state.screen in camera_screens:
            self._blit_live_feed(canvas, live_frame, fonts, pal, state.fatal_error)
        else:
            canvas.fill(pal.bg)

        if state.screen == AppScreen.LIVE:
            hits += self._render_live_hud(canvas, fonts, pal, state, histogram, stats, sync_summary,
                                          latest_thumb_path, now_mono)
        elif state.screen == AppScreen.CAPTURING:
            hits += self._render_capturing(canvas, fonts, pal, state, now_mono)
        elif state.screen == AppScreen.MANUAL:
            hits += self._render_manual(canvas, fonts, pal, state)
        elif state.screen == AppScreen.QUICK_MENU:
            hits += self._render_quick_menu(canvas, fonts, pal, state)
        elif state.screen == AppScreen.FULL_MENU:
            hits += self._render_full_menu(canvas, fonts, pal, state)
        elif state.screen == AppScreen.PRESETS:
            hits += self._render_presets(canvas, fonts, pal, state)
        elif state.screen == AppScreen.GALLERY:
            hits += self._render_gallery(canvas, fonts, pal, state, photos, now_mono)
        elif state.screen == AppScreen.SETTINGS:
            hits += self._render_settings(canvas, fonts, pal, state, stats, sync_summary)
        elif state.screen == AppScreen.PHONE:
            hits += self._render_phone(canvas, fonts, pal, state, stats)
        elif state.screen == AppScreen.ERROR:
            hits += self._render_error_screen(canvas, fonts, pal, state)

        toast = state.active_toast()
        if toast and state.screen != AppScreen.ERROR:
            self._render_toast(canvas, fonts, pal, state, toast)
        return hits

    def _render_toast(self, canvas, fonts, pal, state, toast) -> None:  # type: ignore[override]
        msg = fit_text(fonts.body_bold, toast, W - 60)
        r = pygame.Rect(0, 0, text_width(fonts.body_bold, msg) + 32, 32)
        r.centerx = W // 2
        over_camera = state.screen in (AppScreen.LIVE, AppScreen.CAPTURING, AppScreen.MANUAL)
        r.y = 42 if over_camera else H - M - 32
        draw_rrect(canvas, r, pal.selected_bg, radius=16)
        blit_text(canvas, fonts.body_bold, msg, pal.selected_fg, center=r.center)

    def _blit_live_feed(self, canvas, live_frame, fonts, pal, cam_error) -> None:  # type: ignore[override]
        """4:3 frame at full height, centred; the 26 px side bars stay black (true framing)."""
        self._has_frame = live_frame is not None and live_frame.ndim == 3
        canvas.fill((0, 0, 0))
        if self._has_frame:
            fh, fw = live_frame.shape[:2]
            surf = pygame.image.frombuffer(memoryview(np.ascontiguousarray(live_frame)), (fw, fh), "RGB")
            if (fw, fh) == PV.size:
                canvas.blit(surf, PV.topleft)
            else:
                pygame.transform.smoothscale(surf.convert(canvas), PV.size, canvas.subsurface(PV))
            return
        canvas.fill((6, 6, 6) if pal.mode == "dark" else pal.bg, PV)
        draw_icon(canvas, "shutter", W // 2, 140, 30, pal.text_muted)
        blit_text(canvas, fonts.body, cam_error or "Starting camera…", pal.text_sec, center=(W // 2, 178),
                  max_w=PV.width - 40)

    # ------------------------------------------------------------------ live HUD (HDMI layout, refitted)

    def _render_live_hud(self, canvas, fonts, pal, state, histogram, stats, sync_summary, latest_thumb_path,
                         now_mono) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        if now_mono < state.shutter_flash_until:
            canvas.fill((0, 0, 0))
            pygame.draw.rect(canvas, (255, 255, 255), (0, 0, W, H), 3)
            return hits
        shade = (0, 0, 0) if pal.mode == "dark" else (255, 255, 255)

        # framing guides: corner brackets + centre mark
        if self._has_frame:
            gc = (235, 235, 235)
            l, r = PV.x + 14, PV.right - 14
            for cx, cy, dx, dy in ((l, TOP_H + 10, 14, 14), (r, TOP_H + 10, -14, 14), (l, H - DECK_H - 14, 14, -14),
                                   (r, H - DECK_H - 14, -14, -14)):
                pygame.draw.line(canvas, gc, (cx, cy), (cx + dx, cy), 1)
                pygame.draw.line(canvas, gc, (cx, cy), (cx, cy + dy), 1)
            pygame.draw.line(canvas, gc, (W // 2 - 6, 152), (W // 2 + 6, 152), 1)
            pygame.draw.line(canvas, gc, (W // 2, 146), (W // 2, 158), 1)

        # ---- top bar: chips sized to their text; each hit zone is 40 px tall
        if pal.mode == "dark":
            draw_vgradient(canvas, pygame.Rect(0, 0, W, 54), shade, 170, 0)
        cy, ch = 6, 34
        preset = self._preset_def(state.look_id)
        f = fonts.badge

        def chip_w(label, icon, cap=999):
            return min(cap, text_width(f, label) + 26 + (20 if icon else 0))

        def chip(x, w, label, action, *, icon=None, active=False, payload=None):
            rect = pygame.Rect(x, cy, w, ch)
            self._chip(canvas, fonts, pal, state, rect, label, icon=icon, font=f,
                       active=active or self._pressed(rect.inflate(4, 10), state))
            if action:
                hits.append(HitBox(pygame.Rect(x - 2, 0, w + 4, TOP_H), action, payload))
            return rect.right + 6

        r_set = pygame.Rect(W - 6 - 38, cy, 38, ch)
        mode_lbl = _scene_label(state).upper()
        timer_lbl = f"{state.timer_sec}s" if state.timer_sec > 0 else "Off"
        x = 6
        x = chip(x, chip_w(mode_lbl, None, 96), mode_lbl, "open_mode", active=state.mode != "auto")
        x = chip(x, chip_w(preset.short_label, "presets", 130), preset.short_label, "open_presets", icon="presets",
                 active=preset.id != "none")
        x = chip(x, chip_w(f"{state.zoom:.0f}×", None), f"{state.zoom:.0f}×", "cycle_zoom", active=state.zoom > 1.01)
        x = chip(x, chip_w(timer_lbl, "timer"), timer_lbl, "cycle_timer", icon="timer", active=state.timer_sec > 0)
        if state.flash_mode != "none":
            if state.flash_status == "cooling" and state.flash_ready_in > 0.05:
                fl = f"{int(state.flash_ready_in) + 1}s"
            else:
                fl = state.flash_mode.capitalize()
            x = chip(x, chip_w(fl, "flash"), fl, "cycle_flash", icon="flash_off" if state.flash_mode == "off" else "flash",
                     active=state.flash_status == "firing")

        warn = stats.undervoltage_now or stats.throttled_now or not stats.clock_synced
        right = r_set.x - 5
        if warn:
            draw_circle(canvas, (right - 13, cy + ch // 2), 13, pal.selected_bg)
            draw_icon(canvas, "warn", right - 13, cy + ch // 2 - 1, 14, pal.selected_fg)
            right -= 31
        # status, right-aligned against the settings button
        status, status_act, status_active = None, None, False
        if state.processing_pending > 0:
            status, status_active = f"Saving {state.processing_pending}", True
        elif state.developing_count > 0:
            status = f"Developing {state.developing_count}"
        elif state.pack_counter_enabled and preset.pack_counter:
            status, status_act = f"Pack {state.pack_shots_left}/{state.pack_capacity}", "reset_pack"
        else:
            gb = stats.disk_free_mb / 1024.0
            disk = "Disk low" if stats.disk_low else f"{gb:.0f} GB"
            q = sync_summary.get("pending", 0) + sync_summary.get("failed", 0) + sync_summary.get("uploading", 0)
            if state.sync_enabled and state.sync_offline and q > 0:
                sync = f"Offline ↑{q}"
            elif state.sync_enabled:
                sync = f"↑{q}" if q > 0 else "Synced"
            else:
                sync = "Local"
            status = f"{disk} · {sync}"
            if right - x < text_width(fonts.caption, status) + 20:
                status = disk
        avail = right - x
        if status and avail >= 44:
            sf = fonts.caption if status_act is None and not status_active else f
            w = min(avail, text_width(sf, status) + 20)
            r_st = pygame.Rect(right - w, cy, w, ch)
            if status_active:
                draw_rrect(canvas, r_st, pal.selected_bg, radius=ch // 2)
                blit_text(canvas, sf, status, pal.selected_fg, center=r_st.center, max_w=w - 12)
            else:
                draw_rrect(canvas, r_st, pal.chip_rgba, radius=ch // 2)
                blit_text(canvas, sf, status, pal.text_sec if pal.mode == "light" else pal.fg,
                          center=r_st.center, max_w=w - 12)
            if status_act:
                hits.append(HitBox(pygame.Rect(r_st.x, 0, r_st.width, TOP_H), status_act))
        self._chip(canvas, fonts, pal, state, r_set, None, icon="settings",
                   active=self._pressed(r_set.inflate(4, 10), state))
        hits.append(HitBox(pygame.Rect(r_set.x - 2, 0, W - r_set.x + 2, TOP_H), "open_settings"))

        # ---- bottom deck: readouts, histogram and three big keys; the shutter floats on the right edge
        top = H - DECK_H
        if pal.mode == "dark":
            draw_vgradient(canvas, pygame.Rect(0, top - 28, W, 28), shade, 0, pal.bar_rgba[3])
        draw_alpha_rect(canvas, pygame.Rect(0, top, W, H - top), pal.bar_rgba)
        if pal.mode == "light":
            draw_hairline(canvas, pal, 0, W, top)
        iso = state.iso if state.mode == "manual" else state.live_iso
        shut = format_shutter_us(state.shutter_us if state.mode == "manual" else state.live_shutter_us)
        ro, lab = fonts.readout, fonts.micro
        cells = (("ISO", str(iso), "1600", 1), ("SHUTTER", shut, "1/250", 0),
                 ("EV", f"{state.ev:+.1f}", "+0.0", 2), ("WB", _wb_label(state).upper()[:4], "AUTO", 3))
        x = 2
        for i, (lbl, val, sample, dial) in enumerate(cells):
            cw = max(text_width(ro, sample), text_width(lab, lbl, 1)) + 12
            rect = pygame.Rect(x, top, cw, H - top)
            if i:
                pygame.draw.line(canvas, pal.border_dim, (x, top + 16), (x, H - 16))
            if self._pressed(rect, state):
                draw_rrect(canvas, rect.inflate(-2, -10), (*pal.selected_bg, 235), radius=R_MD)
                fg = sub = pal.selected_fg
            else:
                fg, sub = pal.fg, pal.text_muted if pal.mode == "light" else pal.text_sec
            blit_text(canvas, lab, lbl, sub, topleft=(x + 6, top + 13), tracking=1)
            blit_text(canvas, ro, val, fg, topleft=(x + 6, top + 30), max_w=cw - 8)
            hits.append(HitBox(rect, "open_manual_dial", dial))
            x += cw
        key, kgap = DECK_H - 12, 6
        kx = W - 6 - 3 * key - 2 * kgap
        hist = pygame.Rect(x + 6, top + 10, kx - x - 14, key - 8)
        if hist.width >= 34:
            self._draw_rgb_histogram(canvas, pal, hist, histogram)
        for i, (icon, lbl, action) in enumerate((("sliders", "Quick", "open_quick"),
                                                 ("presets", "Looks", "open_presets"))):
            rect = pygame.Rect(kx + i * (key + kgap), top + 6, key, key)
            pressed = self._pressed(rect, state)
            draw_rrect(canvas, rect, pal.selected_bg if pressed else (*pal.surface, 170), radius=R_LG,
                       border=None if pressed else (*pal.border_mid, 110))
            fg = pal.selected_fg if pressed else pal.fg
            draw_icon(canvas, icon, rect.centerx, rect.y + 20, 19, fg)
            blit_text(canvas, fonts.badge, lbl, fg, center=(rect.centerx, rect.bottom - 12))
            hits.append(HitBox(rect, action))

        r_gal = pygame.Rect(kx + 2 * (key + kgap), top + 6, key, key)
        thumb = (self._load_thumb_surface(str(latest_thumb_path), r_gal.size, cover=True, radius=R_LG)
                 if latest_thumb_path else None)
        pressed = self._pressed(r_gal, state)
        if thumb is not None:
            canvas.blit(thumb, r_gal.topleft)
            draw_rrect(canvas, r_gal, None, radius=R_LG, border=(*pal.fg, 220), border_w=3 if pressed else 2)
        else:
            draw_rrect(canvas, r_gal, pal.selected_bg if pressed else (*pal.surface, 170), radius=R_LG,
                       border=None if pressed else (*pal.border_mid, 110))
            draw_icon(canvas, "gallery", r_gal.centerx, r_gal.centery, 22, pal.selected_fg if pressed else pal.fg)
        hits.append(HitBox(r_gal, "open_gallery"))

        # ---- shutter: floating on the right edge, centred between the top bar and the deck
        c = (W - 44, (TOP_H + top) // 2)
        r_shut = pygame.Rect(W - 96, TOP_H + 8, 96, top - TOP_H - 16)
        down = self._pressed(r_shut, state)
        white = (255, 255, 255)
        draw_circle(canvas, c, 41, (0, 0, 0, 70))
        draw_circle(canvas, c, 35, None, (225, 225, 225) if down else white, 4)
        draw_circle(canvas, c, 24 if down else 27, (205, 205, 205) if down else white)
        if state.burst_count > 1:
            b = pygame.Rect(0, 0, 32, 20)
            b.center = (c[0] - 30, c[1] - 32)
            draw_rrect(canvas, b, (0, 0, 0, 200), radius=10, border=white)
            blit_text(canvas, fonts.micro, f"×{state.burst_count}", white, center=b.center)
        if state.timer_sec > 0:
            b = pygame.Rect(0, 0, 32, 20)
            b.center = (c[0] - 30, c[1] + 32)
            draw_rrect(canvas, b, (0, 0, 0, 200), radius=10, border=white)
            blit_text(canvas, fonts.micro, f"{state.timer_sec}s", white, center=b.center)
        hits.append(HitBox(r_shut, "shutter"))
        return hits

    # ------------------------------------------------------------------ capturing

    def _render_capturing(self, canvas, fonts, pal, state, now_mono) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        if now_mono < state.shutter_flash_until:
            canvas.fill((0, 0, 0))
            pygame.draw.rect(canvas, (255, 255, 255), (0, 0, W, H), 3)
            return hits
        if state.countdown_active:
            draw_alpha_rect(canvas, canvas.get_rect(), (0, 0, 0, 90))
            c = (W // 2, 134)
            draw_circle(canvas, c, 74, pal.scrim_rgba)
            total = max(1, state.timer_sec or state.countdown_remaining or 1)
            frac = max(0.0, min(1.0, max(0.0, state.countdown_end_mono - now_mono) / float(total)))
            n, lit = 36, int(round(frac * 36))
            for i in range(n):
                a = -math.pi / 2 + (i / n) * 2 * math.pi
                p = (int(round(c[0] + math.cos(a) * 64)), int(round(c[1] + math.sin(a) * 64)))
                draw_circle(canvas, p, 3 if i < lit else 2, pal.fg if i < lit else pal.border_mid)
            num = render_text(fonts.countdown, str(max(1, state.countdown_remaining)), pal.fg)
            canvas.blit(num, num.get_rect(center=(c[0], c[1] - 4)))
            blit_text(canvas, fonts.micro, "SELF-TIMER", pal.text_sec, center=(c[0], c[1] + 40), tracking=2)
            r_cancel = pygame.Rect(0, 0, 140, 44)
            r_cancel.center = (c[0], 254)
            self._hbtn(canvas, fonts, pal, state, r_cancel, "Cancel", icon="close")
            hits.append(HitBox(r_cancel, "cancel_capture"))
        else:
            txt = (f"Capturing  {max(1, state.burst_remaining)} of {state.burst_count}"
                   if state.burst_count > 1 else "Capturing…")
            r = pygame.Rect(0, 0, text_width(fonts.body_bold, txt) + 56, 44)
            r.center = (W // 2, 154)
            draw_rrect(canvas, r, pal.scrim_rgba, radius=22, border=pal.border_dim)
            draw_circle(canvas, (r.x + 22, r.centery), 6, pal.fg)
            blit_text(canvas, fonts.body_bold, txt, pal.fg, midleft=(r.x + 36, r.centery))
        return hits

    # ------------------------------------------------------------------ manual (HDMI layout, refitted)

    def _render_manual(self, canvas, fonts, pal, state) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        top = 150
        shade = (0, 0, 0) if pal.mode == "dark" else (255, 255, 255)
        if pal.mode == "dark":
            draw_vgradient(canvas, pygame.Rect(0, top - 24, W, 24), shade, 0, pal.scrim_rgba[3])
        draw_alpha_rect(canvas, pygame.Rect(0, top, W, H - top), pal.scrim_rgba)
        draw_hairline(canvas, pal, 0, W, top)
        blit_text(canvas, fonts.micro, "MANUAL EXPOSURE", pal.fg, midleft=(M + 2, top + 16), tracking=2)
        blit_text(canvas, fonts.caption, "Tap − / + to adjust", pal.text_muted, midleft=(M + 2, top + 32))
        r_auto = pygame.Rect(W - M - 3 * 68 - 2 * 6, top + 4, 68, BTN)
        r_shot = pygame.Rect(r_auto.right + 6, top + 4, 68, BTN)
        r_done = pygame.Rect(r_shot.right + 6, top + 4, 68, BTN)
        self._hbtn(canvas, fonts, pal, state, r_auto, "Auto")
        self._hbtn(canvas, fonts, pal, state, r_shot, "Shoot", icon="shutter", primary=True)
        self._hbtn(canvas, fonts, pal, state, r_done, "Done")
        hits += [HitBox(r_auto, "set_auto"), HitBox(r_shot, "shutter"), HitBox(r_done, "go_live")]

        dials = [("SHUTTER", format_shutter_us(state.shutter_us)), ("ISO", str(state.iso)),
                 ("EV", f"{state.ev:+.1f}"), ("WB", _wb_label(state).upper()),
                 ("METER", METERING_LABELS.get(state.metering_mode, "CTR"))]
        gap = 6
        dw = (W - 2 * M - 4 * gap) // 5
        y0 = top + 50
        for idx, (name, val) in enumerate(dials):
            dr = pygame.Rect(M + idx * (dw + gap), y0, dw, H - y0 - 6)
            is_sel = state.manual_dial == idx
            fg = draw_panel(canvas, dr, palette=pal, state="selected" if is_sel else "normal", radius=R_LG)
            sub = (170, 170, 170) if (is_sel and pal.mode == "light") else pal.text_muted
            blit_text(canvas, fonts.micro, name, sub, topleft=(dr.x + 8, dr.y + 8), tracking=1)
            blit_text(canvas, fonts.readout, val, fg, midleft=(dr.x + 7, dr.y + 34), max_w=dr.width - 12)
            r_m = pygame.Rect(dr.x + 5, dr.bottom - 46, (dr.width - 15) // 2, 42)
            r_p = pygame.Rect(dr.right - 5 - r_m.width, dr.bottom - 46, r_m.width, 42)
            for r, icon in ((r_m, "minus"), (r_p, "plus")):
                pressed = self._pressed(r, state)
                if pressed:
                    draw_rrect(canvas, r, pal.bg if is_sel else pal.fg, radius=R_MD)
                    ic = pal.fg if is_sel else pal.bg
                elif is_sel:
                    draw_rrect(canvas, r, None, radius=R_MD, border=pal.border_mid)
                    ic = pal.selected_fg
                else:
                    draw_rrect(canvas, r, pal.surface_alt, radius=R_MD)
                    ic = pal.fg
                draw_icon(canvas, icon, r.centerx, r.centery, 14, ic)
            hits += [HitBox(r_m, "manual_adj", (idx, -1)), HitBox(r_p, "manual_adj", (idx, 1)),
                     HitBox(pygame.Rect(dr.x, dr.y, dr.width, dr.height - 48), "manual_select", idx)]
        return hits

    # ------------------------------------------------------------------ looks

    def _render_presets(self, canvas, fonts, pal, state) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        cur = self._preset_def(state.look_id)
        self._header(canvas, fonts, pal, "Looks", f"{len(self.cfg.presets.ordered_ids)} presets", max_w=220)
        is_fav = cur.id in state.favorites
        r_fav = pygame.Rect(W - M - 76 - 6 - 84, 2, 84, BTN)
        self._hbtn(canvas, fonts, pal, state, r_fav, "Saved" if is_fav else "Save",
                   icon="star_filled" if is_fav else "star", selected=is_fav)
        hits.append(HitBox(r_fav, "preset_toggle_fav", cur.id))
        r_done = pygame.Rect(W - M - 76, 2, 76, BTN)
        self._hbtn(canvas, fonts, pal, state, r_done, "Done", primary=True)
        hits.append(HitBox(r_done, "go_live"))

        # group filter (40 px tall segments)
        track = pygame.Rect(M, HDR + 4, W - 2 * M, 36)
        draw_rrect(canvas, track, pal.surface, radius=18, border=pal.border_dim)
        labels = [(c, str(len(state.favorites)) if c == "FAV" else t) for c, t in PRESET_GROUPS]
        widths = [text_width(fonts.badge, t) + (18 if c == "FAV" else 0) for c, t in labels]
        pad = (track.width - 4 - sum(widths)) / len(widths)
        x = float(track.x + 2)
        for (code, title), w in zip(labels, widths):
            seg = pygame.Rect(int(round(x)), track.y + 2, int(round(w + pad)), track.height - 4)
            x += w + pad
            active = state.preset_group == code or self._pressed(seg, state)
            if active:
                draw_rrect(canvas, seg, pal.selected_bg, radius=seg.height // 2)
            fg = pal.selected_fg if active else pal.text_sec
            if code == "FAV":
                tw = text_width(fonts.badge, title)
                sx = seg.centerx - (13 + 5 + tw) // 2
                draw_icon(canvas, "star_filled", sx + 6, seg.centery, 12, fg)
                blit_text(canvas, fonts.badge, title, fg, midleft=(sx + 18, seg.centery))
            else:
                blit_text(canvas, fonts.badge, title, fg, center=seg.center)
            hits.append(HitBox(seg.inflate(0, 8), "preset_group", code))

        # 3 cards per page
        ids = self._filtered_preset_ids(state)
        per = 3
        if cur.id in ids and state.preset_scroll >= len(ids):
            state.preset_scroll = (ids.index(cur.id) // per) * per
        max_scroll = max(0, len(ids) - per)
        state.preset_scroll = max(0, min(max_scroll, state.preset_scroll))
        cy, ch, cw, gap = HDR + 46, 124, 124, 6
        r_prev = pygame.Rect(0, cy, 44, ch)
        r_next = pygame.Rect(W - 44, cy, 44, ch)
        for r, icon, dis in ((r_prev, "chevron_l", state.preset_scroll == 0),
                             (r_next, "chevron_r", state.preset_scroll >= max_scroll)):
            if not dis:
                pressed = self._pressed(r, state)
                draw_circle(canvas, r.center, 16, pal.selected_bg if pressed else pal.surface, pal.border_dim)
                draw_icon(canvas, icon, r.centerx, r.centery, 14, pal.selected_fg if pressed else pal.fg)
            else:
                draw_icon(canvas, icon, r.centerx, r.centery, 14, pal.border_mid)
        hits += [HitBox(r_prev, "preset_page", -per), HitBox(r_next, "preset_page", per)]
        x0 = (W - (per * cw + (per - 1) * gap)) // 2
        for i, pid in enumerate(ids[state.preset_scroll: state.preset_scroll + per]):
            card = pygame.Rect(x0 + i * (cw + gap), cy, cw, ch)
            self._compact_card(canvas, fonts, pal, state, card, pid)
            hits.append(HitBox(card, "preset_select", pid))

        # selected look: name + page, description
        iy = cy + ch + 14
        blit_text(canvas, fonts.subtitle, cur.label, pal.fg, midleft=(M + 4, iy), max_w=300)
        blit_text(canvas, fonts.readout_sm,
                  f"{state.preset_scroll + 1}–{min(len(ids), state.preset_scroll + per)} of {len(ids)}",
                  pal.text_muted, midright=(W - M - 4, iy))
        blit_text(canvas, fonts.caption, cur.description, pal.text_sec, midleft=(M + 4, iy + 18), max_w=W - 2 * M - 8)

        # dock: strength - / +, frame and artifacts toggles (no slider)
        dock = pygame.Rect(M, H - 56, W - 2 * M, 50)
        draw_rrect(canvas, dock, pal.surface, radius=R_LG, border=pal.border_dim)
        blit_text(canvas, fonts.micro, "STRENGTH", pal.text_muted, midleft=(dock.x + 10, dock.centery), tracking=1)
        r_m = pygame.Rect(dock.x + 82, dock.y + 5, 42, 40)
        r_p = pygame.Rect(r_m.right + 60, dock.y + 5, 42, 40)
        for r, icon, d in ((r_m, "minus", -0.1), (r_p, "plus", 0.1)):
            pressed = self._pressed(r, state)
            draw_rrect(canvas, r, pal.selected_bg if pressed else pal.surface_alt, radius=R_MD)
            draw_icon(canvas, icon, r.centerx, r.centery, 14, pal.selected_fg if pressed else pal.fg)
            hits.append(HitBox(r, "preset_strength_adj", d))
        blit_text(canvas, fonts.readout, f"{int(round(state.look_strength * 100))}%", pal.fg,
                  center=((r_m.right + r_p.left) // 2, dock.centery))
        tx = r_p.right + 10
        tw_ = (dock.right - 6 - tx - 6) // 2
        for i, (lbl, on, act) in enumerate((("Frame", state.frames_enabled, "toggle_frames"),
                                            ("Artifacts", state.artifacts_enabled, "toggle_artifacts"))):
            r = pygame.Rect(tx + i * (tw_ + 6), dock.y + 5, tw_, 40)
            pressed = self._pressed(r, state)
            fg = draw_panel(canvas, r, palette=pal, state="selected" if (on or pressed) else "normal", radius=R_MD)
            blit_text(canvas, fonts.badge, f"{lbl}  {_on_off(on).upper()}", fg, center=r.center, max_w=r.width - 8)
            hits.append(HitBox(r, act))
        return hits

    def _compact_card(self, canvas, fonts, pal, state, card, pid) -> None:
        pdef = self._preset_def(pid)
        is_sel = pid == state.look_id
        pressed = self._pressed(card, state)
        if is_sel or pressed:
            bg, fg = pal.selected_bg, pal.selected_fg
            sub = pal.text_muted if pal.mode == "dark" else (170, 170, 170)
            draw_rrect(canvas, card, bg, radius=R_LG)
        else:
            bg, fg, sub = pal.surface, pal.fg, pal.text_muted
            draw_rrect(canvas, card, bg, radius=R_LG, border=pal.border_dim)
        tr = pygame.Rect(card.x + 6, card.y + 6, *CARD_THUMB)
        canvas.blit(self._get_preset_thumb_surface(pid, CARD_THUMB), tr.topleft)
        canvas.blit(corner_mask(tr.width, tr.height, R_MD, bg), tr.topleft)
        if is_sel:
            draw_circle(canvas, (tr.x + 13, tr.y + 13), 9, pal.selected_bg)
            draw_icon(canvas, "check", tr.x + 13, tr.y + 13, 11, pal.selected_fg)
        if pid in state.favorites:
            draw_circle(canvas, (tr.right - 13, tr.y + 13), 9, (0, 0, 0, 150))
            draw_icon(canvas, "star_filled", tr.right - 13, tr.y + 12, 10, (255, 255, 255))
        font = fonts.card_title if text_width(fonts.card_title, pdef.label) <= card.width - 14 else fonts.card_title_sm
        blit_text(canvas, font, pdef.label, fg, midleft=(card.x + 8, card.y + 93), max_w=card.width - 14)
        group = _GROUP_NAMES.get(pdef.group_code or "", pdef.group_code or "") if pdef.id != "none" else "No filter"
        blit_text(canvas, fonts.caption, group, sub, midleft=(card.x + 8, card.y + 111), max_w=card.width - 14)

    # ------------------------------------------------------------------ quick menu

    def _render_quick_menu(self, canvas, fonts, pal, state) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        self._header(canvas, fonts, pal, "Quick settings")
        r_done = pygame.Rect(W - M - 76, 2, 76, BTN)
        self._hbtn(canvas, fonts, pal, state, r_done, "Done", primary=True)
        hits.append(HitBox(r_done, "go_live"))
        cur = self._preset_def(state.look_id)
        tiles = [
            ("MODE", _scene_label(state), "shutter", "quick_tile", 0, False),
            ("LOOK", cur.label, "presets", "open_presets", 1, True),
            ("STRENGTH", f"{int(round(state.look_strength * 100))}%", "sliders", "quick_tile", 2, False),
            ("SELF-TIMER", f"{state.timer_sec}s" if state.timer_sec else "Off", "timer", "quick_tile", 3, False),
            ("BURST", f"{state.burst_count} shots" if state.burst_count > 1 else "Single", "burst", "quick_tile", 4, False),
            ("ZOOM", f"{state.zoom:.0f}×", "zoom", "quick_tile", 5, False),
            ("WHITE BAL.", _wb_label(state), "sun", "quick_tile", 6, False),
            ("MORE", "Settings", "menu", "open_full_menu", 7, True),
        ]
        gap = 8
        tw = (W - 2 * M - 3 * gap) // 4
        th = (H - HDR - 8 - M - gap) // 2
        for idx, (title, val, icon, action, payload, nav) in enumerate(tiles):
            rect = pygame.Rect(M + (idx % 4) * (tw + gap), HDR + 8 + (idx // 4) * (th + gap), tw, th)
            sel = state.quick_focus == idx or self._pressed(rect, state)
            fg = draw_panel(canvas, rect, palette=pal, state="selected" if sel else "normal", radius=R_LG)
            sub = (pal.text_muted if pal.mode == "dark" else (170, 170, 170)) if sel else pal.text_muted
            draw_icon(canvas, icon, rect.x + 20, rect.y + 22, 18, fg)
            if nav:
                draw_icon(canvas, "chevron_r", rect.right - 16, rect.y + 22, 12, sub)
            avail = rect.width - 20
            f = fonts.subtitle if text_width(fonts.subtitle, val) <= avail else fonts.body_bold
            blit_text(canvas, f, val, fg, topleft=(rect.x + 10, rect.bottom - 34), max_w=avail)
            blit_text(canvas, fonts.micro, title, sub, topleft=(rect.x + 11, rect.bottom - 52), tracking=1, max_w=avail)
            hits.append(HitBox(rect, action, payload))
        return hits

    # ------------------------------------------------------------------ full menu

    def _render_full_menu(self, canvas, fonts, pal, state) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        self._header(canvas, fonts, pal, "Menu")
        self._back(canvas, fonts, pal, state, "go_live", hits)
        tabs = (("Shoot", "shutter"), ("Exposure", "sliders"), ("Looks", "presets"), ("System", "settings"))
        for i, (name, icon) in enumerate(tabs):
            tr = pygame.Rect(M, HDR + 6 + i * 50, 112, 46)
            sel = state.menu_tab == i or self._pressed(tr, state)
            fg = draw_panel(canvas, tr, palette=pal, state="selected" if sel else "normal", radius=R_MD,
                            border_width=1 if sel else 0)
            draw_icon(canvas, icon, tr.x + 18, tr.centery, 15, fg)
            blit_text(canvas, fonts.body_bold, name, fg, midleft=(tr.x + 34, tr.centery), max_w=tr.width - 38)
            hits.append(HitBox(tr, "menu_tab", i))
        pygame.draw.line(canvas, pal.border_dim, (128, HDR + 6), (128, H - 8), 1)
        rows = self._menu_rows_for_tab(state, pal)
        rh = 44
        for idx, (key, label, val) in enumerate(rows[:6]):
            rr = pygame.Rect(136, HDR + 5 + idx * rh, W - M - 136, rh)
            if idx:
                draw_hairline(canvas, pal, rr.x, rr.right, rr.y)
            if state.menu_row == idx:
                draw_rrect(canvas, pygame.Rect(rr.x, rr.y + 12, 3, rr.height - 24), pal.fg, radius=1)
            blit_text(canvas, fonts.body_bold, label, pal.fg, midleft=(rr.x + 10, rr.centery), max_w=140)
            if key == "open_settings":
                r_go = pygame.Rect(rr.right - 100, rr.y + 3, 100, rr.height - 6)
                self._hbtn(canvas, fonts, pal, state, r_go, "Open", icon="chevron_r")
                hits.append(HitBox(r_go, "menu_adj", (key, 1, idx)))
                continue
            r_inc = pygame.Rect(rr.right - 44, rr.y + 2, 44, rr.height - 4)
            r_dec = pygame.Rect(rr.right - 44 - 104, rr.y + 2, 44, rr.height - 4)
            for r, icon in ((r_dec, "minus"), (r_inc, "plus")):
                pressed = self._pressed(r, state)
                draw_rrect(canvas, r.inflate(-4, -4), pal.selected_bg if pressed else pal.surface_alt, radius=R_MD)
                draw_icon(canvas, icon, r.centerx, r.centery, 13, pal.selected_fg if pressed else pal.fg)
            blit_text(canvas, fonts.readout_sm if len(val) > 6 else fonts.readout, val, pal.fg,
                      center=((r_dec.right + r_inc.left) // 2, rr.centery), max_w=r_inc.left - r_dec.right - 4)
            hits += [HitBox(r_dec, "menu_adj", (key, -1, idx)), HitBox(r_inc, "menu_adj", (key, 1, idx)),
                     HitBox(pygame.Rect(rr.x, rr.y, r_dec.x - rr.x, rr.height), "menu_select", idx)]
        return hits

    # ------------------------------------------------------------------ gallery

    def _render_gallery(self, canvas, fonts, pal, state, photos: list[PhotoRecord], now_mono) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        if not photos:
            self._header(canvas, fonts, pal, "Gallery", "0 photos")
            r_back = self._back(canvas, fonts, pal, state, "gallery_back", hits)
            draw_circle(canvas, (W // 2, 140), 30, pal.surface, pal.border_dim)
            draw_icon(canvas, "gallery", W // 2, 140, 26, pal.text_sec)
            blit_text(canvas, fonts.subtitle, "No photos yet", pal.fg, center=(W // 2, 194))
            blit_text(canvas, fonts.caption, "Photos you take will appear here.", pal.text_muted, center=(W // 2, 216))
            if state.phone_available:
                r_ph = pygame.Rect(r_back.x - 6 - BTN, 2, BTN, BTN)
                self._hbtn(canvas, fonts, pal, state, r_ph, icon="phone")
                hits.append(HitBox(r_ph, "open_phone"))
            return hits
        if state.gallery_fullscreen:
            return self._render_gallery_full(canvas, fonts, pal, state, photos, now_mono, None)

        per = 6
        pages = max(1, (len(photos) + per - 1) // per)
        page = max(0, min(pages - 1, state.gallery_page))
        state.gallery_page = page
        n = len(photos)
        self._header(canvas, fonts, pal, "Gallery", f"{n} photo{'s' if n != 1 else ''}", max_w=170)
        r_back = self._back(canvas, fonts, pal, state, "gallery_back", hits)
        r_next = pygame.Rect(r_back.x - 6 - BTN, 2, BTN, BTN)
        r_prev = pygame.Rect(r_next.x - 56 - BTN, 2, BTN, BTN)
        self._hbtn(canvas, fonts, pal, state, r_prev, icon="chevron_l", disabled=page == 0)
        self._hbtn(canvas, fonts, pal, state, r_next, icon="chevron_r", disabled=page >= pages - 1)
        blit_text(canvas, fonts.readout_sm, f"{page + 1}/{pages}", pal.text_sec,
                  center=((r_prev.right + r_next.left) // 2, HDR // 2))
        hits += [HitBox(r_prev, "gallery_page", -1), HitBox(r_next, "gallery_page", 1)]
        if state.phone_available:
            r_ph = pygame.Rect(r_prev.x - 6 - BTN, 2, BTN, BTN)
            self._hbtn(canvas, fonts, pal, state, r_ph, icon="phone")
            hits.append(HitBox(r_ph, "open_phone"))

        gap = 6
        cw = (W - 2 * M - 2 * gap) // 3
        ch = (H - HDR - 6 - M - gap) // 2
        start = page * per
        for i, rec in enumerate(photos[start: start + per]):
            idx = start + i
            card = pygame.Rect(M + (i % 3) * (cw + gap), HDR + 6 + (i // 3) * (ch + gap), cw, ch)
            sel = state.gallery_index == idx or self._pressed(card, state)
            draw_rrect(canvas, card, pal.surface, radius=R_MD, border=pal.fg if sel else pal.border_dim,
                       border_w=2 if sel else 1)
            mat = pygame.Rect(card.x + 4, card.y + 4, card.width - 8, card.height - 30)
            draw_rrect(canvas, mat, pal.mat, radius=R_SM)
            ts = self._load_thumb_surface(rec.thumb_path, (mat.width - 4, mat.height - 4))
            pdef = self._preset_def(rec.look_id)
            veil, _badge = develop_veil(rec, state, pdef.developing_anim, now_mono)
            if ts is not None:
                tr = ts.get_rect(center=mat.center)
                canvas.blit(ts, tr)
                if veil > 0.0:
                    self._draw_veil(canvas, tr, veil, pdef.developing_anim, pal)
            day, tm = _fmt_captured(rec)
            blit_text(canvas, fonts.card_title_sm, f"{day}  {tm}".strip(), pal.fg,
                      midleft=(card.x + 7, card.bottom - 14), max_w=card.width - 14)
            hits.append(HitBox(card, "gallery_open_idx", idx))
        return hits

    def _render_gallery_full(self, canvas, fonts, pal, state, photos, now_mono, r_back) -> list[HitBox]:  # type: ignore[override]
        """HDMI layout: header, photo on a mat, a row of buttons along the bottom."""
        hits: list[HitBox] = []
        idx = max(0, min(len(photos) - 1, state.gallery_index))
        rec = photos[idx]
        pdef = self._preset_def(rec.look_id)
        day, tm = _fmt_captured(rec)
        self._header(canvas, fonts, pal, f"{day}  {tm}".strip(), f"{idx + 1} of {len(photos)}", max_w=360)
        self._back(canvas, fonts, pal, state, "gallery_back", hits)

        frame = pygame.Rect(M, HDR + 4, W - 2 * M, H - HDR - 4 - 52)
        draw_rrect(canvas, frame, pal.mat, radius=R_LG)
        surf = self._load_full_surface(rec.abs_path, (frame.width - 8, frame.height - 8))
        img_rect = frame
        if surf is not None:
            img_rect = surf.get_rect(center=frame.center)
            canvas.blit(surf, img_rect)
        veil, badge = develop_veil(rec, state, pdef.developing_anim, now_mono)
        if pdef.developing_anim and now_mono < state.developing_until_mono:
            rem = state.developing_until_mono - now_mono
            veil = max(veil, min(1.0, rem / max(0.5, state.developing_duration_sec)))
            badge = f"Developing  {rem:.1f}s"
        if veil > 0.0:
            self._draw_veil(canvas, img_rect, veil, pdef.developing_anim, pal)
        if badge:
            b = pygame.Rect(0, 0, 170, 28)
            b.midtop = (frame.centerx, frame.y + 8)
            draw_rrect(canvas, b, pal.selected_bg, radius=14)
            blit_text(canvas, fonts.badge, badge, pal.selected_fg, center=b.center)
        if state.gallery_show_info:
            info = pygame.Rect(frame.x + 4, frame.bottom - 96, frame.width - 8, 92)
            draw_rrect(canvas, info, pal.surface, radius=R_LG, border=pal.border_dim)
            cells = [("FILE", rec.filename), ("LOOK", pdef.label), ("MODE", rec.scene_mode.title()),
                     ("SIZE", f"{rec.width}×{rec.height}"), ("ISO", str(rec.iso)),
                     ("SHUTTER", format_shutter_us(rec.shutter_us)), ("SYNC", rec.sync_status.title()),
                     ("KB", str(rec.size_bytes // 1024))]
            col_w = [160, 120, 80, 90]
            for ci, (k, v) in enumerate(cells):
                col, row = ci % 4, ci // 4
                cx = info.x + 10 + sum(col_w[:col])
                cy = info.y + 8 + row * 42
                blit_text(canvas, fonts.micro, k, pal.text_muted, topleft=(cx, cy), tracking=1)
                blit_text(canvas, fonts.caption, v, pal.fg, topleft=(cx, cy + 14), max_w=col_w[col] - 8)

        btns: list[tuple[str, str, str, object]] = [("Prev", "chevron_l", "gallery_step", -1),
                                                    ("Next", "chevron_r", "gallery_step", 1),
                                                    ("Info", "info", "gallery_toggle_info", None)]
        if pdef.developing_anim:
            btns.append(("Develop", "develop", "gallery_replay_dev", None))
        btns += [("Delete", "trash", "gallery_ask_delete", None), ("Grid", "grid", "gallery_grid", None)]
        gap = 6
        bw = (W - 2 * M - gap * (len(btns) - 1)) // len(btns)
        for i, (lbl, icon, act, pay) in enumerate(btns):
            rect = pygame.Rect(M + i * (bw + gap), H - 48, bw, 44)
            sel = act == "gallery_toggle_info" and state.gallery_show_info
            self._hbtn(canvas, fonts, pal, state, rect, lbl if bw >= 70 else None, icon=icon, selected=sel)
            hits.append(HitBox(rect, act, pay))

        if state.gallery_confirm_delete:
            hits = self._dialog(canvas, fonts, pal, state, icon="trash", title="Delete this photo?",
                                body="The photo and its files are removed.",
                                cancel=("Cancel", "gallery_cancel_delete"),
                                confirm=("Delete", "gallery_confirm_delete"))
        return hits

    # ------------------------------------------------------------------ settings

    def _render_settings(self, canvas, fonts, pal, state, stats: SystemStats, sync_summary) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        self._header(canvas, fonts, pal, "Settings")
        r_back = self._back(canvas, fonts, pal, state, "go_live", hits)
        wifi = (stats.wifi_ssid or "Connected") if stats.wifi_connected else "Offline"
        cur = self._preset_def(state.look_id)
        items: list[tuple[str, str, str | bool, bool]] = [
            ("theme", "Appearance", pal.mode.title(), True),
            ("date_stamp", "Date / caption stamp", state.date_stamp, False),
            ("frames", "Film & card frames", state.frames_enabled, False),
            ("artifacts", "Grain, leaks & chemistry", state.artifacts_enabled, False),
            ("pack_counter", "Instant pack counter", state.pack_counter_enabled, False),
            ("image_size", "Image resolution", state.image_size.upper(), True),
            ("save_dng", "Save RAW (DNG)", state.save_dng, False),
            ("save_orig", "Save unfiltered original", state.save_original, False),
            ("look", "Active look", cur.label, True),
            ("rotation", "Sensor orientation", f"{state.rotation_deg}°", True),
            ("calibration", "Flat-field calibration", state.calibration_enabled, False),
            ("sync", "Google Drive sync", state.sync_enabled, False),
            ("wifi_info", "Wi-Fi", wifi, False),
            ("phone", "Phone gallery",
             (f"{state.phone_clients} connected" if state.phone_clients else "Scan QR code")
             if state.phone_available else "Off", True),
            ("storage_info", "Storage", f"{stats.disk_free_mb / 1024.0:.1f} GB free", False),
            ("restart", "Restart camera", "", True),
            ("shutdown", "Safe power off", "", True),
            ("about", "About", f"RetroCam v{self.cfg.app.version}", False),
        ]
        per = 6
        max_scroll = max(0, len(items) - per)
        state.settings_scroll = max(0, min(max_scroll, state.settings_scroll))
        r_dn = pygame.Rect(r_back.x - 6 - BTN, 2, BTN, BTN)
        r_up = pygame.Rect(r_dn.x - 6 - BTN, 2, BTN, BTN)
        self._hbtn(canvas, fonts, pal, state, r_up, icon="chevron_u", disabled=state.settings_scroll == 0)
        self._hbtn(canvas, fonts, pal, state, r_dn, icon="chevron_d", disabled=state.settings_scroll >= max_scroll)
        hits += [HitBox(r_up, "settings_scroll", -per + 1), HitBox(r_dn, "settings_scroll", per - 1)]

        rh = 44
        group = pygame.Rect(M, HDR + 5, W - 2 * M - 8, rh * per)
        draw_rrect(canvas, group, pal.surface, radius=R_LG, border=pal.border_dim)
        track = pygame.Rect(W - M - 3, group.y + 6, 3, group.height - 12)
        draw_rrect(canvas, track, pal.border_dim, radius=1)
        th = max(20, int(track.height * per / len(items)))
        ty = track.y + int((track.height - th) * (state.settings_scroll / max(1, max_scroll)))
        draw_rrect(canvas, pygame.Rect(track.x, ty, 3, th), pal.text_sec, radius=1)
        for ri, (key, label, val, nav) in enumerate(items[state.settings_scroll: state.settings_scroll + per]):
            ai = state.settings_scroll + ri
            rr = pygame.Rect(group.x, group.y + ri * rh, group.width, rh)
            if ri:
                draw_hairline(canvas, pal, rr.x + 12, rr.right - 12, rr.y)
            if self._pressed(rr, state):
                draw_rrect(canvas, rr.inflate(-6, -6), pal.surface_hover, radius=R_MD)
            elif state.settings_row == ai and not isinstance(val, bool):
                draw_rrect(canvas, rr.inflate(-6, -6), pal.surface_alt, radius=R_MD)
            blit_text(canvas, fonts.body_bold, label, pal.fg, midleft=(rr.x + 12, rr.centery), max_w=230)
            right = rr.right - 12
            if isinstance(val, bool):
                draw_toggle_switch(canvas, pygame.Rect(right - 40, rr.centery - 11, 40, 22), val, pal)
            else:
                if nav:
                    draw_icon(canvas, "chevron_r", right - 5, rr.centery, 12, pal.text_muted)
                    right -= 18
                if key in ("shutdown", "restart"):
                    draw_icon(canvas, "power" if key == "shutdown" else "restart", right - 8, rr.centery, 15, pal.text_sec)
                if val:
                    blit_text(canvas, fonts.caption, str(val), pal.text_sec, midright=(right, rr.centery), max_w=170)
            hits.append(HitBox(rr, "settings_activate", (key, ai)))

        if state.confirm_shutdown and state.power_action == "restart":
            hits = self._dialog(canvas, fonts, pal, state, icon="restart", title="Restart RetroCam?",
                                body="Photos are saved first. Back in about 40 s.",
                                cancel=("Cancel", "shutdown_cancel"), confirm=("Restart", "shutdown_confirm"))
        elif state.confirm_shutdown:
            hits = self._dialog(canvas, fonts, pal, state, icon="power", title="Power off RetroCam?",
                                body="Photos and the sync queue are saved first.",
                                cancel=("Cancel", "shutdown_cancel"), confirm=("Power off", "shutdown_confirm"))
        return hits

    # ------------------------------------------------------------------ phone

    def _render_phone(self, canvas, fonts, pal, state, stats) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        self._header(canvas, fonts, pal, "Phone gallery", max_w=220)
        self._back(canvas, fonts, pal, state, "phone_back", hits)
        online = state.phone_available and bool(state.phone_url) and not state.phone_ip.startswith("127.")
        card = pygame.Rect(M, HDR + 8, 200, 200)
        if online:
            draw_rrect(canvas, card, (255, 255, 255), radius=R_LG, border=pal.border_mid if pal.mode == "light" else None)
            qr = self._qr_surface(state.phone_url, card.width - 6, pal)
            canvas.blit(qr, qr.get_rect(center=card.center))
            host = state.phone_url.split("//", 1)[-1].split("/", 1)[0]
            blit_text(canvas, fonts.readout_sm, host, pal.fg, center=(card.centerx, card.bottom + 16), max_w=card.width)
            blit_text(canvas, fonts.caption, "Private key for this camera", pal.text_muted,
                      center=(card.centerx, card.bottom + 34), max_w=card.width)
        else:
            draw_rrect(canvas, card, pal.surface, radius=R_LG, border=pal.border_dim)
            draw_icon(canvas, "wifi", card.centerx, card.centery - 30, 26, pal.text_sec)
            msg = "Phone gallery is off" if not state.phone_available else "No Wi-Fi connection"
            blit_text(canvas, fonts.body_bold, msg, pal.fg, center=(card.centerx, card.centery + 10), max_w=card.width - 16)
            blit_text(canvas, fonts.caption, "Use your phone's hotspot or", pal.text_sec,
                      center=(card.centerx, card.centery + 32), max_w=card.width - 16)
            blit_text(canvas, fonts.caption, "come back to home Wi-Fi", pal.text_sec,
                      center=(card.centerx, card.centery + 48), max_w=card.width - 16)
        x0 = card.right + 14
        cw = W - M - x0
        y = HDR + 12
        for i, (a, b) in enumerate((("Point your phone's camera", "at the code"), ("Tap the link", "no app needed"),
                                    ("Browse, save, shoot", "favourites, remote"))):
            draw_circle(canvas, (x0 + 11, y + 12), 11, pal.selected_bg if i == 0 else pal.surface_alt)
            blit_text(canvas, fonts.badge, str(i + 1), pal.selected_fg if i == 0 else pal.fg, center=(x0 + 11, y + 12))
            blit_text(canvas, fonts.body_bold, a, pal.fg, midleft=(x0 + 30, y + 5), max_w=cw - 30)
            blit_text(canvas, fonts.caption, b, pal.text_muted, midleft=(x0 + 30, y + 21), max_w=cw - 30)
            y += 38
        ssid = stats.wifi_ssid if stats.wifi_connected and stats.wifi_ssid else (
            "Connected" if stats.wifi_connected else "Not connected")
        net = pygame.Rect(x0, y + 2, cw, 40)
        draw_rrect(canvas, net, pal.surface, radius=R_MD, border=pal.border_dim)
        draw_icon(canvas, "wifi", net.x + 18, net.centery, 16, pal.fg)
        blit_text(canvas, fonts.body_bold, ssid, pal.fg, midleft=(net.x + 34, net.centery), max_w=net.width - 42)
        pill = pygame.Rect(x0, net.bottom + 8, cw, 34)
        if state.phone_clients:
            draw_rrect(canvas, pill, pal.selected_bg, radius=17)
            n = state.phone_clients
            blit_text(canvas, fonts.badge, f"{n} phone{'s' if n != 1 else ''} connected", pal.selected_fg,
                      center=pill.center, max_w=pill.width - 16)
        else:
            draw_rrect(canvas, pill, pal.surface, radius=17, border=pal.border_dim)
            blit_text(canvas, fonts.caption, "Waiting for a phone…", pal.text_sec, center=pill.center,
                      max_w=pill.width - 16)
        r_new = pygame.Rect(x0, H - M - 44, cw, 44)
        self._hbtn(canvas, fonts, pal, state, r_new, "New link (signs out phones)", disabled=not state.phone_available)
        if state.phone_available:
            hits.append(HitBox(r_new, "phone_new_link"))
        return hits

    # ------------------------------------------------------------------ error

    def _render_error_screen(self, canvas, fonts, pal, state) -> list[HitBox]:  # type: ignore[override]
        hits: list[HitBox] = []
        box = pygame.Rect(40, 24, 400, 272)
        draw_rrect(canvas, box, pal.surface, radius=18, border=pal.border_dim)
        draw_circle(canvas, (box.centerx, box.y + 46), 26, pal.surface_alt)
        draw_icon(canvas, "warn", box.centerx, box.y + 44, 24, pal.fg)
        blit_text(canvas, fonts.title, "Camera needs attention", pal.fg, center=(box.centerx, box.y + 98))
        msg = state.fatal_error or "Camera unavailable. Check the ribbon cable."
        words, lines, cur = msg.split(), [], ""
        for w in words:
            trial = f"{cur} {w}".strip()
            if text_width(fonts.body, trial) <= box.width - 48 or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        if len(lines) > 2:
            lines = [lines[0], " ".join(lines[1:])]
        for li, line in enumerate(lines[:2]):
            blit_text(canvas, fonts.body, line, pal.text_sec, center=(box.centerx, box.y + 128 + li * 20),
                      max_w=box.width - 48)
        r_retry = pygame.Rect(box.x + 24, box.bottom - 68, 168, 48)
        r_set = pygame.Rect(box.right - 192, box.bottom - 68, 168, 48)
        self._hbtn(canvas, fonts, pal, state, r_retry, "Retry camera", primary=True)
        self._hbtn(canvas, fonts, pal, state, r_set, "Settings", icon="settings")
        hits += [HitBox(r_retry, "retry_camera"), HitBox(r_set, "open_settings")]
        return hits


def make_renderer(cfg, canvas_size: tuple[int, int]) -> UiRenderer:
    """The compact renderer for the 480x320 SPI canvas, the original one otherwise."""
    if tuple(canvas_size) == (W, H):
        return CompactUiRenderer(cfg)
    return UiRenderer(cfg)
