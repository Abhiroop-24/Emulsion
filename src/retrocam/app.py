"""Main RetroCam application coordinator."""

from __future__ import annotations

from datetime import datetime
import logging
import os
from pathlib import Path
import random
import threading
import time
from typing import Any, Callable
import numpy as np
import pygame

from retrocam.camera import (
    CameraBackend,
    StillCaptureResult,
    analogue_gain_to_iso,
    build_manual_controls,
    build_scene_controls,
)
from retrocam.config.schema import RetroCamConfig
from retrocam.flash import FiringRecord, FlashController
from retrocam.display import DisplayBackend
from retrocam.input import InputEvent, InputSource
from retrocam.pipeline import CaptureJob, ProcessingWorker, compute_rgb_histogram, next_zoom
from retrocam.storage import StorageDB, StorageManager, allocate_photo_paths
from retrocam.system import SystemMonitor, SystemStats, execute_safe_shutdown, sd_notify
from retrocam.ui import (
    AppScreen,
    BURST_OPTIONS,
    EV_STEPS,
    HitBox,
    IMAGE_SIZES,
    KELVIN_STEPS,
    LOOK_IDS,
    TIMER_OPTIONS,
    UiRenderer,
    UiState,
)

from retrocam.ui.screens_compact import make_renderer  # noqa: E402

log = logging.getLogger("retrocam.app")

PreviewLookFn = Callable[[np.ndarray, str, float], np.ndarray]


def _seconds_since_boot() -> float:
    """Seconds since the kernel started (CLOCK_BOOTTIME on Linux)."""
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return float("nan")


class RetroCamApp:
    """Single-process orchestrator tying camera, pipeline, UI, storage, sync, and system monitor."""

    def __init__(
        self,
        *,
        cfg: RetroCamConfig,
        camera: CameraBackend,
        display: DisplayBackend,
        input_source: InputSource,
        db: StorageDB,
        storage_mgr: StorageManager,
        worker: ProcessingWorker,
        monitor: SystemMonitor | None = None,
        sync_worker: Any | None = None,
        preview_look_fn: PreviewLookFn | None = None,
        shutdown_dry_run: bool = False,
        flash: FlashController | None = None,
        phone: Any | None = None,
    ) -> None:
        self.cfg = cfg
        self.phone = phone
        self._last_live_frame: np.ndarray | None = None
        self._last_stats: SystemStats | None = None
        self._phone_ip_checked = 0.0
        self.camera = camera
        self.display = display
        self.input_source = input_source
        self.db = db
        self.storage_mgr = storage_mgr
        self.worker = worker
        self.monitor = monitor
        self.sync_worker = sync_worker
        self.preview_look_fn = preview_look_fn
        self.shutdown_dry_run = shutdown_dry_run
        self.flash = flash

        self.state = UiState(
            theme_mode=cfg.app.theme_mode,
            rotation_deg=cfg.camera.rotation_deg,
            look_id=cfg.defaults.look if cfg.defaults.look in cfg.presets.presets else "none",
            look_strength=cfg.defaults.look_strength,
            frames_enabled=cfg.defaults.frames_enabled,
            artifacts_enabled=cfg.defaults.artifacts_enabled,
            polaroid_frame=cfg.defaults.frames_enabled,
            pack_counter_enabled=cfg.defaults.pack_counter_enabled,
            pack_shots_left=cfg.presets.pack_capacity,
            pack_capacity=cfg.presets.pack_capacity,
            live_look_preview=cfg.defaults.live_look_preview,
            favorites=list(cfg.presets.default_favorites),
            date_stamp=cfg.defaults.date_stamp,
            image_size=cfg.defaults.image_size,
            save_dng=cfg.defaults.save_dng,
            save_original=cfg.defaults.save_original,
            timer_sec=cfg.defaults.self_timer_sec,
            burst_count=cfg.defaults.burst_count,
            calibration_enabled=cfg.calibration.enabled,
            sync_enabled=cfg.sync.enabled,
            mild_sharpen=cfg.camera.still.mild_sharpen,
            flash_mode=flash.mode if flash is not None and flash.fitted else "none",
        )
        self.renderer = make_renderer(cfg, display.logical_size)
        self._rng = random.SystemRandom()
        self._last_click_pos: tuple[int, int] | None = None
        self._hitboxes: list[HitBox] = []
        self._running = False
        self._capture_thread: threading.Thread | None = None
        self._capture_lock = threading.Lock()
        self._last_hist: np.ndarray | None = None
        self._last_frame_id = -1
        self._live_view_logged = False
        self._shutter_requested = False
        self._app_start_mono = time.monotonic()
        self._scene_keys = tuple(cfg.scenes.keys())
        self._preset_keys = cfg.presets.ordered_ids
        self._wb_keys = tuple(cfg.camera.wb_presets.keys())
        self._iso_values = tuple(e.iso for e in cfg.camera.iso_gain_map)
        self._shutter_values = cfg.camera.shutter_presets_us
        self._last_alert_check = 0.0
        self._last_toast_err: str | None = None

    def apply_camera_controls(self) -> None:
        if self.state.mode == "manual":
            ctrls = build_manual_controls(
                self.cfg.camera,
                self.camera.capabilities.controls,
                iso=self.state.iso,
                shutter_us=self.state.shutter_us,
                ev=self.state.ev,
                wb_preset=self.state.wb_preset,
                wb_kelvin=self.state.wb_kelvin,
                metering_mode=self.state.metering_mode,
                zoom=self.state.zoom,
                mild_sharpen=self.state.mild_sharpen,
            )
        else:
            scene = self.cfg.scenes.get(self.state.scene_key, self.cfg.scenes["auto"])
            ctrls = build_scene_controls(
                scene,
                self.cfg.camera,
                self.camera.capabilities.controls,
                ev_override=self.state.ev if abs(self.state.ev) > 0.01 else None,
                wb_preset=self.state.wb_preset,
                wb_kelvin=self.state.wb_kelvin,
                metering_override=self.state.metering_mode if self.state.metering_mode != 0 else None,
                zoom=self.state.zoom,
                mild_sharpen=self.state.mild_sharpen,
            )
        self.camera.set_controls(ctrls)

    def handle_event(self, ev: InputEvent) -> None:
        if ev.kind == "quit":
            self._running = False
            return
        if ev.kind == "move":
            self.state.hover_pos = ev.pos
            return
        if ev.kind == "right_click":
            self._go_back()
            return
        if ev.kind == "click" and ev.pos is not None:
            self._last_click_pos = ev.pos
            for hb in reversed(self._hitboxes):
                if hb.rect.collidepoint(ev.pos):
                    self._dispatch_action(hb.action, hb.payload)
                    return
            return
        if ev.kind == "wheel":
            self._handle_wheel(ev.delta)
            return
        if ev.kind == "key":
            self._handle_key(ev.key)

    def _go_back(self) -> None:
        if self.state.screen == AppScreen.GALLERY:
            if self.state.gallery_confirm_delete:
                self.state.gallery_confirm_delete = False
            elif self.state.gallery_fullscreen:
                self.state.gallery_fullscreen = False
                self.state.gallery_show_info = False
            else:
                self.state.transition(AppScreen.LIVE)
        elif self.state.screen == AppScreen.SETTINGS and self.state.confirm_shutdown:
            self.state.confirm_shutdown = False
        elif self.state.screen == AppScreen.CAPTURING:
            self._cancel_capture()
        elif self.state.screen != AppScreen.LIVE:
            self.state.transition(AppScreen.LIVE)

    def _handle_key(self, key: str) -> None:
        if key == "q":
            self._running = False
        elif key == "space":
            if self.state.screen in (AppScreen.LIVE, AppScreen.MANUAL, AppScreen.QUICK_MENU, AppScreen.PRESETS):
                self.state.transition(AppScreen.LIVE)
                self._trigger_shutter()
        elif key == "escape":
            self._go_back()
        elif key == "f":
            self.state.transition(
                AppScreen.LIVE if self.state.screen == AppScreen.QUICK_MENU else AppScreen.QUICK_MENU
            )
        elif key == "m":
            if self.state.screen == AppScreen.MANUAL:
                self.state.transition(AppScreen.LIVE)
            else:
                self.state.mode = "manual"
                self.apply_camera_controls()
                self.state.transition(AppScreen.MANUAL)
        elif key == "g":
            self.state.gallery_fullscreen = False
            self.state.transition(AppScreen.GALLERY)
        elif key == "s":
            self.state.transition(AppScreen.SETTINGS)
        elif key == "z":
            self.state.zoom = next_zoom(self.state.zoom)
            self.apply_camera_controls()
        elif key == "l":
            self._cycle_look(1)
        elif key == "p":
            self.state.transition(
                AppScreen.LIVE if self.state.screen == AppScreen.PRESETS else AppScreen.PRESETS
            )
        elif key == "t":
            self.state.theme_mode = "light" if self.state.theme_mode == "dark" else "dark"
        elif key in ("up", "down", "left", "right", "enter"):
            self._handle_dpad_key(key)

    def _handle_dpad_key(self, key: str) -> None:
        if self.state.screen == AppScreen.MANUAL:
            if key == "left":
                self.state.manual_dial = (self.state.manual_dial - 1) % 5
            elif key == "right":
                self.state.manual_dial = (self.state.manual_dial + 1) % 5
            elif key == "up":
                self._adjust_manual_dial(self.state.manual_dial, 1)
            elif key == "down":
                self._adjust_manual_dial(self.state.manual_dial, -1)
            elif key == "enter":
                self.state.transition(AppScreen.LIVE)
        elif self.state.screen == AppScreen.QUICK_MENU:
            if key == "left":
                self.state.quick_focus = (self.state.quick_focus - 1) % 8
            elif key == "right":
                self.state.quick_focus = (self.state.quick_focus + 1) % 8
            elif key == "up":
                self.state.quick_focus = (self.state.quick_focus - 4) % 8
            elif key == "down":
                self.state.quick_focus = (self.state.quick_focus + 4) % 8
            elif key == "enter":
                if self.state.quick_focus == 7:
                    self.state.transition(AppScreen.FULL_MENU)
                else:
                    self._cycle_quick_tile(self.state.quick_focus, 1)
        elif self.state.screen == AppScreen.GALLERY:
            photos = self.db.list_photos(limit=200)
            if not photos:
                return
            if key == "left":
                self.state.gallery_index = max(0, self.state.gallery_index - 1)
            elif key == "right":
                self.state.gallery_index = min(len(photos) - 1, self.state.gallery_index + 1)
            elif key == "enter":
                self.state.gallery_fullscreen = not self.state.gallery_fullscreen
        elif self.state.screen == AppScreen.PRESETS:
            if key == "left":
                self.state.preset_scroll = max(0, self.state.preset_scroll - 1)
            elif key == "right":
                self.state.preset_scroll += 1
            elif key == "up":
                self.state.look_strength = round(min(1.0, self.state.look_strength + 0.05), 2)
            elif key == "down":
                self.state.look_strength = round(max(0.0, self.state.look_strength - 0.05), 2)
            elif key == "enter":
                self.state.transition(AppScreen.LIVE)

    def _handle_wheel(self, delta: int) -> None:
        if delta == 0:
            return
        step = 1 if delta > 0 else -1
        if self.state.screen == AppScreen.LIVE:
            self.state.zoom = next_zoom(self.state.zoom)
            self.apply_camera_controls()
        elif self.state.screen == AppScreen.MANUAL:
            self._adjust_manual_dial(self.state.manual_dial, step)
        elif self.state.screen == AppScreen.QUICK_MENU:
            self._cycle_quick_tile(self.state.quick_focus, step)
        elif self.state.screen == AppScreen.SETTINGS:
            self.state.settings_scroll = max(0, self.state.settings_scroll - step)
        elif self.state.screen == AppScreen.PRESETS:
            self.state.look_strength = round(max(0.0, min(1.0, self.state.look_strength + 0.05 * step)), 2)
        elif self.state.screen == AppScreen.GALLERY:
            if self.state.gallery_fullscreen:
                photos = self.db.list_photos(limit=200)
                if photos:
                    self.state.gallery_index = (self.state.gallery_index - step) % len(photos)
            else:
                self.state.gallery_page = max(0, self.state.gallery_page - step)

    def _dispatch_action(self, action: str, payload: Any) -> None:
        if action == "go_live":
            self.state.confirm_shutdown = False
            self.state.transition(AppScreen.LIVE)
        elif action == "open_mode":
            self._cycle_mode_or_scene(1)
        elif action == "cycle_look":
            self._cycle_look(1)
        elif action == "cycle_zoom":
            self.state.zoom = next_zoom(self.state.zoom)
            self.apply_camera_controls()
        elif action == "cycle_timer":
            idx = TIMER_OPTIONS.index(self.state.timer_sec) if self.state.timer_sec in TIMER_OPTIONS else 0
            self.state.timer_sec = TIMER_OPTIONS[(idx + 1) % len(TIMER_OPTIONS)]
        elif action == "cycle_flash":
            self._cycle_flash(1)
        elif action == "open_quick":
            self.state.transition(AppScreen.QUICK_MENU)
        elif action == "open_presets":
            self.state.transition(AppScreen.PRESETS)
        elif action == "toggle_theme":
            self.state.theme_mode = "light" if self.state.theme_mode == "dark" else "dark"
            self.state.set_toast(f"Theme: {self.state.theme_mode.title()} Mode", 1.8)
        elif action == "toggle_frames":
            self.state.frames_enabled = not self.state.frames_enabled
            self.state.polaroid_frame = self.state.frames_enabled
        elif action == "toggle_artifacts":
            self.state.artifacts_enabled = not self.state.artifacts_enabled
        elif action == "reset_pack":
            self.state.pack_shots_left = self.state.pack_capacity
            self.state.set_toast("Fresh film pack loaded (8/8)", 1.8)
        elif action == "preset_group":
            self.state.preset_group = str(payload)
            self.state.preset_scroll = 0
        elif action == "preset_page":
            self.state.preset_scroll = max(0, self.state.preset_scroll + int(payload))
        elif action == "preset_select":
            pid = str(payload)
            if pid in self.cfg.presets.presets:
                self.state.look_id = pid
        elif action == "preset_toggle_fav":
            pid = str(payload)
            if pid in self.state.favorites:
                if len(self.state.favorites) > 1:
                    self.state.favorites.remove(pid)
                else:
                    self.state.set_toast("Keep at least 1 favorite")
            else:
                max_f = self.cfg.presets.max_favorites
                if len(self.state.favorites) >= max_f:
                    self.state.set_toast(f"Max {max_f} favorites; unstar one first")
                else:
                    self.state.favorites.append(pid)
        elif action == "preset_strength_slider":
            slider_rect = payload
            if self._last_click_pos is not None and slider_rect.width > 0:
                frac = (self._last_click_pos[0] - slider_rect.x) / float(slider_rect.width)
                snapped = round(max(0.0, min(1.0, frac)) * 20.0) / 20.0
                self.state.look_strength = snapped
        elif action == "preset_strength_adj":
            step = float(payload)
            self.state.look_strength = round(max(0.0, min(1.0, self.state.look_strength + step)) * 20.0) / 20.0
        elif action == "open_full_menu":
            self.state.transition(AppScreen.FULL_MENU)
        elif action == "open_settings":
            self.state.confirm_shutdown = False
            self.state.transition(AppScreen.SETTINGS)
        elif action == "open_gallery":
            self.state.gallery_fullscreen = False
            self.state.gallery_confirm_delete = False
            self.state.transition(AppScreen.GALLERY)
        elif action == "open_manual_dial":
            self.state.manual_dial = int(payload or 0)
            self.state.mode = "manual"
            self.apply_camera_controls()
            self.state.transition(AppScreen.MANUAL)
        elif action == "set_auto":
            self.state.mode = "auto"
            self.state.scene_key = "auto"
            self.state.ev = 0.0
            self.apply_camera_controls()
            self.state.transition(AppScreen.LIVE)
        elif action == "shutter":
            self._trigger_shutter()
        elif action == "cancel_capture":
            self._cancel_capture()
        elif action == "quick_tile":
            idx = int(payload)
            self.state.quick_focus = idx
            self._cycle_quick_tile(idx, 1)
        elif action == "menu_tab":
            self.state.menu_tab = int(payload)
            self.state.menu_row = 0
        elif action == "menu_select":
            self.state.menu_row = int(payload)
            # "All settings" is the last System row (moves down one when the Flash row is shown)
            open_idx = 5 if self.state.flash_mode != "none" else 4
            if self.state.menu_tab == 3 and self.state.menu_row == open_idx:
                self.state.transition(AppScreen.SETTINGS)
        elif action == "menu_adj":
            row_key, delta, idx = payload
            self.state.menu_row = idx
            self._adjust_menu_key(row_key, delta)
        elif action == "manual_select":
            self.state.manual_dial = int(payload)
        elif action == "manual_adj":
            dial_idx, delta = payload
            self.state.manual_dial = dial_idx
            self._adjust_manual_dial(dial_idx, delta)
        elif action == "gallery_back":
            self._go_back()
        elif action == "gallery_page":
            self.state.gallery_page = max(0, self.state.gallery_page + int(payload))
        elif action == "gallery_open_idx":
            self.state.gallery_index = int(payload)
            self.state.gallery_fullscreen = True
            self.state.gallery_show_info = False
            self.state.gallery_confirm_delete = False
        elif action == "gallery_step":
            photos = self.db.list_photos(limit=200)
            if photos:
                self.state.gallery_index = (self.state.gallery_index + int(payload)) % len(photos)
        elif action == "gallery_toggle_info":
            self.state.gallery_show_info = not self.state.gallery_show_info
        elif action == "gallery_replay_dev":
            self.state.developing_until_mono = time.monotonic() + self.state.developing_duration_sec
        elif action == "gallery_grid":
            self.state.gallery_fullscreen = False
            self.state.gallery_show_info = False
        elif action == "gallery_ask_delete":
            self.state.gallery_confirm_delete = True
        elif action == "gallery_cancel_delete":
            self.state.gallery_confirm_delete = False
        elif action == "gallery_confirm_delete":
            photos = self.db.list_photos(limit=200)
            if photos and 0 <= self.state.gallery_index < len(photos):
                target_id = photos[self.state.gallery_index].id
                self.storage_mgr.delete_photo_and_files(target_id)
                self.state.gallery_index = max(0, self.state.gallery_index - 1)
                self.state.set_toast("Photo deleted")
            self.state.gallery_confirm_delete = False
            self.state.gallery_fullscreen = False
        elif action == "settings_scroll":
            self.state.settings_scroll = max(0, self.state.settings_scroll + int(payload))
        elif action == "settings_activate":
            key, idx = payload
            self.state.settings_row = idx
            self._activate_setting(key)
        elif action == "shutdown_cancel":
            self.state.confirm_shutdown = False
        elif action == "shutdown_confirm":
            self.state.confirm_shutdown = False
            restart = self.state.power_action == "restart"
            self.state.set_toast("Saving photos, then restarting…" if restart else "Saving photos, then powering off…", 8.0)
            self.worker.wait_idle(timeout=8.0)
            if self.flash is not None:
                self.flash.off()
            ok, msg = execute_safe_shutdown(dry_run=self.shutdown_dry_run, reboot=restart)
            if not ok:
                self.state.set_toast(f"{'Restart' if restart else 'Shutdown'} failed: {msg}")
            elif not self.shutdown_dry_run:
                self._running = False
        elif action == "open_phone":
            if self.state.screen != AppScreen.PHONE:
                self.state.phone_return = self.state.screen
            self._refresh_phone_state(force=True)
            self.state.transition(AppScreen.PHONE)
        elif action == "phone_back":
            self.state.transition(self.state.phone_return if self.state.phone_return != AppScreen.PHONE else AppScreen.LIVE)
        elif action == "phone_new_link":
            if self.phone is not None:
                self.phone.rotate_token()
                self._refresh_phone_state(force=True)
                self.state.set_toast("New link: old phones signed out", 2.2)
        elif action == "retry_camera":
            self.state.fatal_error = None
            self.camera.stop()
            self.camera.start()
            if self.camera.status.connected:
                self.apply_camera_controls()
                self.state.transition(AppScreen.LIVE)
            else:
                self.state.fatal_error = self.camera.status.error_message or "Camera still unavailable"

    def _cycle_mode_or_scene(self, step: int) -> None:
        # Order: auto, manual, then non-auto scenes from config
        seq: list[tuple[str, str]] = [("auto", "auto"), ("manual", "auto")]
        for k in self._scene_keys:
            if k != "auto":
                seq.append(("scene", k))
        cur = ("manual", "auto") if self.state.mode == "manual" else (self.state.mode, self.state.scene_key)
        idx = seq.index(cur) if cur in seq else 0
        nxt_mode, nxt_scene = seq[(idx + step) % len(seq)]
        self.state.mode = nxt_mode
        self.state.scene_key = nxt_scene
        self.apply_camera_controls()

    def _cycle_look(self, step: int) -> None:
        keys = tuple(self.state.favorites) if self.state.favorites else self._preset_keys
        if not keys:
            keys = ("none",)
        idx = keys.index(self.state.look_id) if self.state.look_id in keys else -1
        self.state.look_id = keys[(idx + step) % len(keys)]

    def _cycle_quick_tile(self, idx: int, step: int) -> None:
        if idx == 0:
            self._cycle_mode_or_scene(step)
        elif idx == 1:
            self._cycle_look(step)
        elif idx == 2:
            val = round(self.state.look_strength + 0.25 * step, 2)
            if val > 1.0:
                val = 0.0
            elif val < 0.0:
                val = 1.0
            self.state.look_strength = val
        elif idx == 3:
            i = TIMER_OPTIONS.index(self.state.timer_sec) if self.state.timer_sec in TIMER_OPTIONS else 0
            self.state.timer_sec = TIMER_OPTIONS[(i + step) % len(TIMER_OPTIONS)]
        elif idx == 4:
            i = BURST_OPTIONS.index(self.state.burst_count) if self.state.burst_count in BURST_OPTIONS else 0
            self.state.burst_count = BURST_OPTIONS[(i + step) % len(BURST_OPTIONS)]
        elif idx == 5:
            self.state.zoom = next_zoom(self.state.zoom)
            self.apply_camera_controls()
        elif idx == 6:
            self._step_wb(step)

    def _adjust_menu_key(self, key: str, step: int) -> None:
        if key == "mode_scene":
            self._cycle_mode_or_scene(step)
        elif key == "timer":
            self._cycle_quick_tile(3, step)
        elif key == "burst":
            self._cycle_quick_tile(4, step)
        elif key == "zoom":
            self._cycle_quick_tile(5, step)
        elif key == "image_size":
            i = IMAGE_SIZES.index(self.state.image_size) if self.state.image_size in IMAGE_SIZES else 0
            self.state.image_size = IMAGE_SIZES[(i + step) % len(IMAGE_SIZES)]
        elif key == "save_dng":
            self.state.save_dng = not self.state.save_dng
        elif key == "shutter":
            self._adjust_manual_dial(0, step)
        elif key == "iso":
            self._adjust_manual_dial(1, step)
        elif key == "ev":
            self._adjust_manual_dial(2, step)
        elif key == "wb":
            self._adjust_manual_dial(3, step)
        elif key == "metering":
            self._adjust_manual_dial(4, step)
        elif key == "sharpen":
            self.state.mild_sharpen = not self.state.mild_sharpen
            self.apply_camera_controls()
        elif key == "look":
            keys = self._preset_keys
            idx = keys.index(self.state.look_id) if self.state.look_id in keys else 0
            self.state.look_id = keys[(idx + step) % len(keys)]
        elif key == "look_strength":
            self._cycle_quick_tile(2, step)
        elif key == "polaroid_frame":
            self.state.frames_enabled = not self.state.frames_enabled
            self.state.polaroid_frame = self.state.frames_enabled
        elif key == "artifacts":
            self.state.artifacts_enabled = not self.state.artifacts_enabled
        elif key == "theme":
            self.state.theme_mode = "light" if self.state.theme_mode == "dark" else "dark"
        elif key == "live_preview":
            self.state.live_look_preview = not self.state.live_look_preview
        elif key == "date_stamp":
            self.state.date_stamp = not self.state.date_stamp
        elif key == "save_orig":
            self.state.save_original = not self.state.save_original
        elif key == "rotation":
            self.state.rotation_deg = 0 if self.state.rotation_deg == 180 else 180
            self.camera.set_rotation(self.state.rotation_deg)
        elif key == "calibration":
            self.state.calibration_enabled = not self.state.calibration_enabled
        elif key == "sync":
            self._toggle_sync()
        elif key == "flash":
            self._cycle_flash(step)
        elif key == "open_settings":
            self.state.transition(AppScreen.SETTINGS)

    def _activate_setting(self, key: str) -> None:
        if key == "theme":
            self.state.theme_mode = "light" if self.state.theme_mode == "dark" else "dark"
        elif key == "date_stamp":
            self.state.date_stamp = not self.state.date_stamp
        elif key == "frames":
            self.state.frames_enabled = not self.state.frames_enabled
            self.state.polaroid_frame = self.state.frames_enabled
        elif key == "artifacts":
            self.state.artifacts_enabled = not self.state.artifacts_enabled
        elif key == "pack_counter":
            self.state.pack_counter_enabled = not self.state.pack_counter_enabled
        elif key == "image_size":
            i = IMAGE_SIZES.index(self.state.image_size) if self.state.image_size in IMAGE_SIZES else 0
            self.state.image_size = IMAGE_SIZES[(i + 1) % len(IMAGE_SIZES)]
        elif key == "save_dng":
            self.state.save_dng = not self.state.save_dng
        elif key == "save_orig":
            self.state.save_original = not self.state.save_original
        elif key == "look":
            self.state.transition(AppScreen.PRESETS)
        elif key == "rotation":
            self.state.rotation_deg = 0 if self.state.rotation_deg == 180 else 180
            self.camera.set_rotation(self.state.rotation_deg)
        elif key == "calibration":
            self.state.calibration_enabled = not self.state.calibration_enabled
        elif key == "sync":
            self._toggle_sync()
        elif key == "shutdown":
            self.state.power_action = "poweroff"
            self.state.confirm_shutdown = True
        elif key == "restart":
            self.state.power_action = "restart"
            self.state.confirm_shutdown = True
        elif key == "phone":
            self._dispatch_action("open_phone", None)

    def _cycle_flash(self, step: int) -> None:
        if self.flash is None or not self.flash.fitted:
            return
        self.state.flash_mode = self.flash.cycle_mode(step)
        self.state.flash_status = self.flash.status()
        self.state.set_toast(f"Flash: {self.state.flash_mode.capitalize()}", 1.2)

    def _toggle_sync(self) -> None:
        self.state.sync_enabled = not self.state.sync_enabled
        if self.state.sync_enabled:
            self.db.enqueue_existing_local_photos()
            if self.sync_worker is not None:
                self.sync_worker.set_enabled(True)
        elif self.sync_worker is not None:
            self.sync_worker.set_enabled(False)

    def _step_wb(self, step: int) -> None:
        # Cycle presets first, then explicit Kelvin steps
        options: list[tuple[str, int | None]] = [(k, None) for k in self._wb_keys] + [
            ("kelvin", k) for k in KELVIN_STEPS
        ]
        cur = ("kelvin", self.state.wb_kelvin) if self.state.wb_kelvin is not None else (self.state.wb_preset, None)
        idx = options.index(cur) if cur in options else 0
        nxt_preset, nxt_k = options[(idx + step) % len(options)]
        self.state.wb_preset = nxt_preset if nxt_k is None else "auto"
        self.state.wb_kelvin = nxt_k
        self.apply_camera_controls()

    def _adjust_manual_dial(self, dial_idx: int, step: int) -> None:
        if dial_idx == 0:  # Shutter
            i = self._shutter_values.index(self.state.shutter_us) if self.state.shutter_us in self._shutter_values else 8
            self.state.shutter_us = self._shutter_values[max(0, min(len(self._shutter_values) - 1, i + step))]
        elif dial_idx == 1:  # ISO
            i = self._iso_values.index(self.state.iso) if self.state.iso in self._iso_values else 0
            self.state.iso = self._iso_values[max(0, min(len(self._iso_values) - 1, i + step))]
        elif dial_idx == 2:  # EV
            closest = min(range(len(EV_STEPS)), key=lambda j: abs(EV_STEPS[j] - self.state.ev))
            self.state.ev = EV_STEPS[max(0, min(len(EV_STEPS) - 1, closest + step))]
        elif dial_idx == 3:  # WB
            self._step_wb(step)
            return
        elif dial_idx == 4:  # Metering
            self.state.metering_mode = (self.state.metering_mode + step) % 3
        self.apply_camera_controls()

    def _trigger_shutter(self) -> None:
        if not self.camera.status.connected:
            self.state.set_toast("Camera unavailable")
            return
        can_cap, err = self.storage_mgr.can_capture()
        if not can_cap:
            self.state.set_toast(err or "Disk full")
            return
        with self._capture_lock:
            if self._capture_thread is not None and self._capture_thread.is_alive():
                return
            if self.state.countdown_active:
                return
            if self.state.timer_sec > 0:
                self.state.countdown_active = True
                self.state.countdown_end_mono = time.monotonic() + float(self.state.timer_sec)
                self.state.countdown_remaining = self.state.timer_sec
                self.state.transition(AppScreen.CAPTURING)
            else:
                self._launch_capture_thread()

    def _cancel_capture(self) -> None:
        self.state.countdown_active = False
        self.state.countdown_remaining = 0
        self.state.transition(AppScreen.LIVE)

    def _launch_capture_thread(self) -> None:
        self.state.countdown_active = False
        self.state.burst_remaining = self.state.burst_count
        self.state.shutter_flash_until = time.monotonic() + 0.09
        self.state.transition(AppScreen.LIVE)
        t = threading.Thread(target=self._run_capture_sequence, name="capture-seq", daemon=True)
        self._capture_thread = t
        t.start()

    def _run_capture_sequence(self) -> None:
        count = max(1, min(5, self.state.burst_count))
        for i in range(count):
            self.state.burst_remaining = count - i
            shutter_mono = time.monotonic()
            try:
                clock_ok = self.monitor.get_stats().clock_synced if self.monitor else True
                now_dt = datetime.now()
                paths = allocate_photo_paths(
                    self.storage_mgr.dcim_dir,
                    self.storage_mgr.thumbs_dir,
                    now=now_dt,
                    clock_synced=clock_ok,
                )
                dng_tmp = (
                    self.cfg.app.data_dir / "tmp" / f"{paths.stem}.dng"
                    if self.state.save_dng
                    else None
                )
                still, flash_rec = self._capture_with_flash(dng_tmp)
                self.state.shutter_flash_until = time.monotonic() + 0.08
                seed = self._rng.randint(1, 0x7FFFFFFF)
                pdef = self.cfg.presets.presets.get(self.state.look_id)
                if pdef is not None and pdef.pack_counter and self.state.pack_counter_enabled:
                    if self.state.pack_shots_left > 1:
                        self.state.pack_shots_left -= 1
                    else:
                        # Auto-reload cosmetic counter seamlessly (never blocks shooting!)
                        self.state.pack_shots_left = self.state.pack_capacity
                self.state.fresh_photos[paths.rel_path] = time.monotonic()
                if pdef is not None and pdef.developing_anim:
                    self.state.recent_instant_rel_paths[paths.rel_path] = (
                        time.monotonic() + self.state.developing_duration_sec
                    )
                metadata = dict(still.metadata)
                if flash_rec is not None:
                    metadata["RetroCamFlash"] = flash_rec.as_dict()
                job = CaptureJob(
                    image_rgb=still.image_rgb,
                    metadata=metadata,
                    paths=paths,
                    captured_dt=now_dt,
                    clock_unsynced=not clock_ok,
                    look_id=self.state.look_id,
                    look_strength=self.state.look_strength,
                    date_stamp=self.state.date_stamp,
                    image_size=self.state.image_size,
                    scene_mode="manual" if self.state.mode == "manual" else self.state.scene_key,
                    ev=self.state.ev,
                    wb_label=f"{self.state.wb_kelvin}K" if self.state.wb_kelvin else self.state.wb_preset,
                    zoom=self.state.zoom,
                    mild_sharpen=self.state.mild_sharpen,
                    save_original=self.state.save_original,
                    jpeg_quality=self.cfg.camera.still.jpeg_quality,
                    enqueue_upload=self.state.sync_enabled,
                    render_seed=seed,
                    frames_enabled=self.state.frames_enabled,
                    artifacts_enabled=self.state.artifacts_enabled,
                    dng_temp_path=still.dng_temp_path,
                    postprocess_hints={"polaroid_frame": self.state.frames_enabled},
                    shutter_mono=shutter_mono,
                )
                if not self.worker.submit(job):
                    self.state.set_toast("Save queue busy, skipped frame")
            except Exception as exc:
                log.exception("Still capture failed: %s", exc)
                self.state.set_toast(f"Capture error: {exc}")
                break
        self.state.burst_remaining = 0

    def _capture_with_flash(self, dng_tmp: Path | None) -> tuple[StillCaptureResult, FiringRecord | None]:
        """Capture one still, firing the flash around it when the mode asks for it.

        Sequence: light on -> (On/Auto) let auto exposure adapt in live view ->
        capture -> light off. Fill keeps the exposure metered before the light
        came on. The controller's watchdog cuts the light at 2 s regardless.
        """
        fl = self.flash
        if fl is None or not fl.fitted:
            return self.camera.capture_still(save_dng=self.state.save_dng, dng_temp_path=dng_tmp), None
        latest = self.camera.get_latest_frame()
        pre_meta = dict(latest.metadata) if latest is not None else None
        fire, reason = fl.decide(pre_meta)
        rec = FiringRecord(mode=fl.mode, fired=False, reason=reason)
        if not fire:
            still = self.camera.capture_still(save_dng=self.state.save_dng, dng_temp_path=dng_tmp)
            return still, rec

        def newest_meta() -> tuple[int, dict[str, Any]] | None:
            pkt = self.camera.get_latest_frame()
            return (pkt.frame_id, pkt.metadata) if pkt is not None else None

        with fl.lit(rec):
            exposure_meta = None
            if fl.mode == "fill":
                exposure_meta = pre_meta
            else:
                # leave ~0.7 s of the 2 s for the still itself; a button-press light has
                # already used some of it pressing and ramping up
                budget = min(fl.cfg.ae_settle_max_ms / 1000.0, fl.on_time_left() - 0.7)
                rec.ae_wait_ms = fl.wait_for_exposure(newest_meta, budget) * 1000.0
            t_cap = time.monotonic()
            still = self.camera.capture_still(
                save_dng=self.state.save_dng, dng_temp_path=dng_tmp, exposure_meta=exposure_meta
            )
            rec.extra["capture_ms"] = round((time.monotonic() - t_cap) * 1000.0, 1)
        if rec.watchdog_tripped:
            self.state.set_toast("Flash timed out (2 s limit)")
        return still, rec

    def step_once(self, canvas: pygame.Surface) -> None:
        now = time.monotonic()
        for ev in self.input_source.poll():
            self.handle_event(ev)
        if self._shutter_requested:
            self._shutter_requested = False
            self._dispatch_action("shutter", None)

        if self.state.countdown_active:
            rem = self.state.countdown_end_mono - now
            if rem <= 0.0:
                self._launch_capture_thread()
            else:
                self.state.countdown_remaining = int(np.ceil(rem))

        if not self.camera.status.connected and self.camera.status.error_message:
            self.state.fatal_error = self.camera.status.error_message
            if self.state.screen == AppScreen.LIVE:
                self.state.transition(AppScreen.ERROR)
        elif self.camera.status.connected and self.state.screen == AppScreen.ERROR:
            self.state.fatal_error = None
            self.state.transition(AppScreen.LIVE)

        pkt = self.camera.get_latest_frame()
        live_frame: np.ndarray | None = None
        if pkt is not None:
            live_frame = pkt.frame_rgb
            if pkt.frame_id != self._last_frame_id:
                self._last_frame_id = pkt.frame_id
                if pkt.frame_id % 2 == 0 or self._last_hist is None:  # 15 Hz is plenty for a histogram
                    self._last_hist = compute_rgb_histogram(live_frame)
                self.state.live_shutter_us = int(pkt.metadata.get("ExposureTime", self.state.shutter_us))
                self.state.live_iso = analogue_gain_to_iso(
                    float(pkt.metadata.get("AnalogueGain", 1.0)),
                    self.cfg.camera.iso_gain_map,
                )
            if (
                self.preview_look_fn is not None
                and self.state.live_look_preview
                and self.state.look_id != "none"
            ):
                live_frame = self.preview_look_fn(live_frame, self.state.look_id, self.state.look_strength)

        self.state.processing_pending = self.worker.saving_count
        self.state.developing_count = self.worker.rendering_count
        self.state.sync_offline = self.sync_worker is not None and not getattr(self.sync_worker, "online", True)
        if self.flash is not None and self.flash.fitted:
            self.state.flash_mode = self.flash.mode
            self.state.flash_status = self.flash.status()
            self.state.flash_ready_in = self.flash.ready_in()
        self.state.live_fps = self.camera.status.measured_fps

        stats = self.monitor.get_stats() if self.monitor else SystemStats(clock_synced=True, disk_free_mb=10240)
        self._last_stats = stats
        self._last_live_frame = live_frame
        self._refresh_phone_state()
        if now - self._last_alert_check > 3.0:
            self._last_alert_check = now
            if stats.undervoltage_now:
                self.state.set_toast("LOW POWER: undervoltage detected!", 2.8)
            elif stats.disk_critical:
                self.state.set_toast("DISK FULL: free space critically low!", 2.8)
            elif self.worker.last_error and self.worker.last_error != self._last_toast_err:
                self._last_toast_err = self.worker.last_error
                self.state.set_toast(self.worker.last_error, 3.0)

        sync_summary = self.db.get_sync_summary()
        photos = self.db.list_photos(limit=200) if self.state.screen == AppScreen.GALLERY else []

        self._hitboxes = self.renderer.render(
            canvas,
            state=self.state,
            live_frame=live_frame,
            histogram=self._last_hist,
            stats=stats,
            sync_summary=sync_summary,
            photos=photos,
            latest_thumb_path=self.worker.last_thumb_path,
            now_mono=now,
        )
        self.display.present(canvas)
        if not self._live_view_logged and live_frame is not None:
            self._live_view_logged = True
            log.info(
                "Live view up: %.1f s after kernel start, %.1f s after app start",
                _seconds_since_boot(), now - self._app_start_mono,
            )

    def run(self, max_seconds: float | None = None) -> None:
        self._running = True
        self.camera.start()
        if self.camera.status.connected:
            self.apply_camera_controls()
        self.worker.start()
        if self.monitor:
            self.monitor.start()
        if self.sync_worker:
            if self.state.sync_enabled:
                # Catch up on photos taken while sync was off or before a crash/power cut.
                try:
                    queued = self.db.enqueue_existing_local_photos()
                    if queued:
                        log.info("Queued %d pending photo(s) for upload at startup", queued)
                except Exception as exc:
                    log.warning("Startup upload catch-up failed: %s", exc)
            self.sync_worker.start()
        self.display.start()

        canvas = pygame.Surface(self.display.logical_size)
        clock = pygame.time.Clock()
        t0 = time.monotonic()
        last_wdog = t0
        last_stats = t0
        frames = 0
        sd_notify("READY=1\nSTATUS=RetroCam live")
        try:
            while self._running:
                now_m = time.monotonic()
                if max_seconds is not None and (now_m - t0) >= max_seconds:
                    break
                if now_m - last_wdog >= 5.0:
                    sd_notify("WATCHDOG=1")
                    last_wdog = now_m
                try:
                    self.step_once(canvas)
                except Exception as exc:
                    log.exception("UI loop error recovered: %s", exc)
                    self.state.set_toast(f"Recovered error: {exc}")
                clock.tick(self.cfg.app.target_fps)
                frames += 1
                if now_m - last_stats >= 60.0:
                    self._log_live_stats(frames / max(1e-6, now_m - last_stats))
                    last_stats, frames = now_m, 0
        finally:
            sd_notify("STOPPING=1")
            self.stop()

    def _log_live_stats(self, ui_fps: float) -> None:
        """Once a minute: camera and UI frame rates, CPU temperature and load."""
        stats = self.monitor.get_stats() if self.monitor else None
        temp = stats.cpu_temp_c if stats and stats.cpu_temp_c is not None else float("nan")
        try:
            load1 = os.getloadavg()[0]
        except (AttributeError, OSError):
            load1 = float("nan")
        log.info(
            "Live stats: camera %.1f fps, UI %.1f fps, CPU %.1f C, load %.2f, screen %s",
            self.camera.status.measured_fps, ui_fps, temp, load1, self.state.screen.name,
        )

    def wait_capture_idle(self, timeout: float = 10.0) -> bool:
        """Wait for any in-flight capture thread AND background processing worker."""
        t = self._capture_thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        return self.worker.wait_idle(timeout=timeout)

    def request_shutter(self) -> None:
        """Press the shutter from outside the UI (SIGUSR1; safe from a signal handler)."""
        self._shutter_requested = True

    def request_stop(self) -> None:
        """Ask the main loop to exit (safe from a signal handler)."""
        self._running = False

    # ------------------------------------------------------------------ phone gallery hooks

    def _refresh_phone_state(self, force: bool = False) -> None:
        if self.phone is None:
            self.state.phone_available = False
            return
        self.state.phone_available = bool(getattr(self.phone, "running", False))
        self.state.phone_clients = self.phone.active_clients()
        now = time.monotonic()
        if force or now - self._phone_ip_checked > 3.0:
            self._phone_ip_checked = now
            from retrocam.web.server import local_ip

            ip = local_ip()
            self.state.phone_ip = ip
            self.state.phone_url = self.phone.url(ip)

    def phone_preview_rgb(self) -> np.ndarray | None:
        """Latest frame as shown on the screen (with the live Look preview), for the phone remote."""
        return self._last_live_frame

    def phone_status(self) -> dict[str, Any]:
        st = self._last_stats
        look = self.cfg.presets.presets.get(self.state.look_id)
        return {
            "look": self.state.look_id,
            "lookLabel": look.label if look is not None and self.state.look_id != "none" else "",
            "tempC": st.cpu_temp_c if st is not None else None,
            "wifi": st.wifi_ssid if st is not None else "",
            "offline": self.state.sync_offline,
            "syncEnabled": self.state.sync_enabled,
            "developing": self.state.developing_count,
            "saving": self.state.processing_pending,
            "flash": self.state.flash_mode,
            "screen": self.state.screen.value,
            "version": self.cfg.app.version,
        }

    def phone_look_label(self, look_id: str) -> str:
        if look_id == "none":
            return "No look"
        look = self.cfg.presets.presets.get(look_id)
        return look.label if look is not None else look_id.replace("_", " ").title()

    def phone_connected(self, ip: str) -> None:
        log.info("Phone gallery: phone connected from %s", ip)
        self.state.set_toast("Phone connected", 1.8)

    def phone_retry_uploads(self) -> int:
        return self.db.retry_failed_now()

    def stop(self) -> None:
        self._running = False
        if self.phone is not None:
            self.phone.stop()
        if self.flash is not None:
            self.flash.off()  # first, before anything that could hang
        if self._capture_thread is not None and self._capture_thread.is_alive():
            self._capture_thread.join(timeout=3.0)
        if self.flash is not None:
            self.flash.close()
        if self.sync_worker:
            self.sync_worker.stop()
        if self.monitor:
            self.monitor.stop()
        self.worker.wait_idle(timeout=5.0)
        self.worker.stop()
        self.camera.stop()
        self.display.stop()
        self.db.close()
