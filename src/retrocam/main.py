"""CLI entrypoint for RetroCam."""

from __future__ import annotations

import argparse
from datetime import datetime
import logging
from pathlib import Path
import signal
import sys

if __name__ == "__main__":
    # Boot speed: pygame looks up its default font through pkg_resources, which takes
    # ~2 s to import from a cold SD card. Without it pygame uses its own loader.
    import os as _os

    _os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    sys.modules.setdefault("pkg_resources", None)  # type: ignore[arg-type]

import pygame

from retrocam.app import RetroCamApp
from retrocam.camera import FakeCameraBackend, Picamera2Backend
from retrocam.config import ConfigValidationError, load_config
from retrocam.display import (
    HeadlessDisplayBackend,
    MirrorDisplayBackend,
    SdlDisplayBackend,
    SpiFramebufferBackend,
    SpiFramebufferStub,
)
from retrocam.flash import FlashController, install_flash_safety, make_driver
from retrocam.input import CompositeInputSource, FakeInputSource, SdlInputSource
from retrocam.logging_setup import setup_logging
from retrocam.pipeline import CaptureJob, ProcessingWorker
from retrocam.storage import StorageDB, StorageManager, allocate_photo_paths
from retrocam.system import SystemMonitor, is_nocam_flagged, sync_from_rtc_if_present
from retrocam.ui import AppScreen


def display_mode(cfg, args) -> str:
    """hdmi | spi | both, from --display, the legacy spi_fb backend name, or app.display."""
    if getattr(args, "display", None):
        return args.display
    if cfg.app.display_backend == "spi_fb":
        return "spi"
    return cfg.app.display


def build_display_and_input(cfg, args):
    """Display backend + input source for the configured screen(s). Returns (display, input, touch)."""
    mode = display_mode(cfg, args)
    if args.spi_stub:
        return SpiFramebufferStub(logical_size=(640, 480)), FakeInputSource(), None
    hdmi_size = (cfg.app.logical_width, cfg.app.logical_height)
    size = (cfg.spi.width, cfg.spi.height) if mode in ("spi", "both") else hdmi_size
    touch = None
    if mode in ("spi", "both") and cfg.spi.touch_enabled:
        from retrocam.input.evdev_touch import EvdevTouchSource

        touch = EvdevTouchSource(cfg.spi.touch_matrix, size, cfg.spi.touch_device)
    if mode == "spi":
        display = SpiFramebufferBackend(size, cfg.spi.fb_device, cfg.spi.sw_rotate)
        return display, CompositeInputSource(touch), touch
    sdl = SdlDisplayBackend(
        logical_size=size,
        fullscreen=False if args.windowed else cfg.app.fullscreen,
        hide_cursor=cfg.app.hide_cursor,
        title=cfg.app.name,
        prefer_kms=args.kms,
    )
    inp = SdlInputSource(logical_size=size)
    if mode == "both":
        mirror = SpiFramebufferBackend(size, cfg.spi.fb_device, cfg.spi.sw_rotate, own_display=False)
        return MirrorDisplayBackend(sdl, mirror), CompositeInputSource(inp, touch), touch
    return sdl, inp, None


def render_headless_screenshots(config_dir: Path, out_dir: Path, size: tuple[int, int] = (640, 480)) -> list[Path]:
    """Render all key RetroCam screens at 640x480 and 320x240 using test fixtures."""
    cfg = load_config(config_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_db_dir = out_dir / "_fixture_data"
    db = StorageDB(tmp_db_dir / "retrocam.db")
    mgr = StorageManager(db, tmp_db_dir / "DCIM", tmp_db_dir / "thumbs")
    cam = FakeCameraBackend(preview_size=(640, 480), still_size=(640, 480))
    disp = HeadlessDisplayBackend(logical_size=size)
    inp = FakeInputSource()
    worker = ProcessingWorker(cfg, db)
    preview_fn = None
    try:
        from retrocam.looks import apply_look_pipeline, apply_preview_look
        worker.set_look_hook(apply_look_pipeline)
        preview_fn = apply_preview_look
    except ImportError:
        pass
    app = RetroCamApp(
        cfg=cfg,
        camera=cam,
        display=disp,
        input_source=inp,
        db=db,
        storage_mgr=mgr,
        worker=worker,
        preview_look_fn=preview_fn,
        shutdown_dry_run=True,
    )
    cam.start()
    worker.start()
    disp.start()
    saved: list[Path] = []
    try:
        # Create two fixture gallery photos so Gallery & thumbnail preview look realistic
        for idx, (look_id, scene_mode) in enumerate([("instant600_warm", "auto"), ("digicam_2003", "landscape")]):
            res = cam.capture_still(save_dng=False)
            dt = datetime(2026, 12, 15, 19, 30 + idx, 0)
            paths = allocate_photo_paths(mgr.dcim_dir, mgr.thumbs_dir, now=dt, clock_synced=True)
            worker.submit(
                CaptureJob(
                    image_rgb=res.image_rgb,
                    metadata=res.metadata,
                    paths=paths,
                    captured_dt=dt,
                    clock_unsynced=False,
                    look_id=look_id,
                    look_strength=1.0,
                    date_stamp=True,
                    image_size="5mp",
                    scene_mode=scene_mode,
                    ev=0.0,
                    wb_label="auto",
                    zoom=1.0,
                    mild_sharpen=True,
                    save_original=False,
                    jpeg_quality=92,
                    enqueue_upload=False,
                )
            )
        worker.wait_idle(timeout=15.0)
        canvas = disp.create_canvas()

        # 1. Live View
        app.state.transition(AppScreen.LIVE)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "01_live"))

        # 2. Quick Menu (Fn) + Preset Carousel (Dark + Light)
        app.state.transition(AppScreen.QUICK_MENU)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "02_quick_menu"))

        app.state.look_id = "instant600_warm"
        app.state.transition(AppScreen.PRESETS)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "02b_presets_dark"))

        app.state.theme_mode = "light"
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "02c_presets_light"))
        app.state.theme_mode = "dark"

        # 3. Full Menu
        app.state.transition(AppScreen.FULL_MENU)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "03_full_menu"))

        # 4. Manual Controls
        app.state.mode = "manual"
        app.state.transition(AppScreen.MANUAL)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "04_manual"))

        # 5. Countdown overlay
        import time as _time
        app.state.countdown_active = True
        app.state.countdown_remaining = 2
        app.state.countdown_end_mono = _time.monotonic() + 1.8
        app.state.transition(AppScreen.CAPTURING)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "05_countdown"))
        app.state.countdown_active = False

        # 6. Gallery Grid + Fullscreen Info
        app.state.transition(AppScreen.GALLERY)
        app.state.gallery_fullscreen = False
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "06_gallery_grid"))

        app.state.gallery_fullscreen = True
        app.state.gallery_show_info = True
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "07_gallery_full"))
        app.state.gallery_fullscreen = False
        app.state.gallery_show_info = False

        # 7. Settings (Dark & Light) + Light Live + Error Toast
        app.state.transition(AppScreen.SETTINGS)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "08_settings"))
        app.state.settings_scroll = 99  # clamps to the end: Restart and Safe power off rows
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "08d_settings_end"))
        app.state.settings_scroll = 0
        app.state.power_action = "restart"
        app.state.confirm_shutdown = True
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "08c_settings_restart"))
        app.state.confirm_shutdown = False

        app.state.theme_mode = "light"
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "08b_settings_light"))

        app.state.transition(AppScreen.LIVE)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "01b_live_light"))
        app.state.theme_mode = "dark"

        # 8. Phone gallery QR screen (waiting, connected, light) and the gallery's phone button
        from retrocam.web.server import PhoneGallery

        phone = PhoneGallery(db, mgr, tmp_db_dir, port=0, host="127.0.0.1")
        if phone.start():
            try:
                app.phone = phone
                app.state.transition(AppScreen.GALLERY)
                app.step_once(canvas)
                saved.extend(disp.save_pair(out_dir, "06b_gallery_phone_button"))
                app._dispatch_action("open_phone", None)
                app.state.phone_ip = "192.168.1.12"
                app.state.phone_url = phone.url("192.168.1.12")
                app._phone_ip_checked = _time.monotonic() + 3600
                app.step_once(canvas)
                saved.extend(disp.save_pair(out_dir, "10_phone_qr"))
                phone.note_client("192.168.1.40")
                app.step_once(canvas)
                saved.extend(disp.save_pair(out_dir, "10b_phone_connected"))
                app.state.theme_mode = "light"
                app.step_once(canvas)
                saved.extend(disp.save_pair(out_dir, "10c_phone_light"))
                app.state.theme_mode = "dark"
            finally:
                phone.stop()
                app.phone = None

        app.state.transition(AppScreen.LIVE)
        app.state.set_toast("LOW POWER: undervoltage detected!", 10.0)
        app.step_once(canvas)
        saved.extend(disp.save_pair(out_dir, "09_toast"))
    finally:
        worker.stop()
        cam.stop()
        disp.stop()
        db.close()
    return saved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RetroCam digital camera app")
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[2] / "config")
    parser.add_argument("--headless-screenshots", type=Path, default=None)
    parser.add_argument("--fake-camera", action="store_true")
    parser.add_argument("--windowed", action="store_true")
    parser.add_argument("--kms", action="store_true")
    parser.add_argument("--spi-stub", action="store_true")
    parser.add_argument("--display", choices=("hdmi", "spi", "both"), default=None,
                        help="override app.display from config/app.yaml")
    parser.add_argument("--ignore-nocam", action="store_true")
    parser.add_argument("--duration", type=float, default=None)
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigValidationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if args.headless_screenshots is not None:
        size = (cfg.spi.width, cfg.spi.height) if display_mode(cfg, args) in ("spi", "both") else (640, 480)
        files = render_headless_screenshots(args.config, args.headless_screenshots, size)
        print(f"Generated {len(files)} screenshots in {args.headless_screenshots}")
        return 0

    if not args.ignore_nocam and is_nocam_flagged(cfg.app.nocam_flag_path):
        print(f"Escape hatch flag present ({cfg.app.nocam_flag_path}); exiting cleanly.")
        return 0

    log = setup_logging(cfg.app.log_dir)
    sync_from_rtc_if_present()

    db = StorageDB(cfg.app.data_dir / "retrocam.db")
    mgr = StorageManager(db, cfg.app.dcim_dir, cfg.app.data_dir / "thumbs")
    camera = FakeCameraBackend() if args.fake_camera else Picamera2Backend(cfg.camera)
    display, inp, touch = build_display_and_input(cfg, args)

    # Flash first: whatever state a crash left it in, it is forced off here
    flash = FlashController(cfg.flash, make_driver(cfg.flash, cfg.app.data_dir))

    worker = ProcessingWorker(cfg, db)
    monitor = SystemMonitor(cfg.app.dcim_dir)

    # Wire looks and sync worker cleanly when available (M4/M5)
    preview_fn = None
    sync_worker = None
    try:
        from retrocam.looks import apply_look_pipeline, apply_preview_look
        worker.set_look_hook(apply_look_pipeline)
        preview_fn = apply_preview_look
    except ImportError:
        pass
    try:
        from retrocam.sync import RcloneSyncWorker
        sync_worker = RcloneSyncWorker(cfg.sync, db)
    except ImportError:
        pass

    app = RetroCamApp(
        cfg=cfg,
        camera=camera,
        display=display,
        input_source=inp,
        db=db,
        storage_mgr=mgr,
        worker=worker,
        monitor=monitor,
        sync_worker=sync_worker,
        preview_look_fn=preview_fn,
        flash=flash,
    )
    if cfg.phone.enabled:
        try:
            from retrocam.web.server import PhoneGallery, PhoneHooks

            phone = PhoneGallery(
                db, mgr, cfg.app.data_dir,
                PhoneHooks(
                    request_shutter=app.request_shutter,
                    preview_rgb=app.phone_preview_rgb,
                    camera_status=app.phone_status,
                    look_label=app.phone_look_label,
                    on_new_client=app.phone_connected,
                    retry_uploads=app.phone_retry_uploads,
                ),
                port=cfg.phone.port,
                allow_delete=cfg.phone.allow_delete,
                remote_shutter=cfg.phone.remote_shutter,
                camera_name=cfg.app.name,
            )
            if phone.start():
                app.phone = phone
        except Exception:  # noqa: BLE001 - the camera must start even if the web side cannot
            log.exception("Phone gallery failed to start")
    # SIGTERM (systemctl stop) now ends the loop cleanly instead of killing Python mid-write
    install_flash_safety(flash.off, request_stop=app.request_stop)
    # Remote shutter for tests and soak runs: pkill -USR1 -f '^/usr/bin/python3 -m retrocam.main'
    if hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, lambda _s, _f: app.request_shutter())
    log.info("Starting RetroCam v%s flash=%s", cfg.app.version, flash.driver.name)
    if touch is not None:
        touch.start()
    try:
        app.run(max_seconds=args.duration)
    finally:
        if touch is not None:
            touch.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
