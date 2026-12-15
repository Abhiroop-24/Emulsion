from pathlib import Path
import pygame

from retrocam.app import RetroCamApp
from retrocam.camera import FakeCameraBackend
from retrocam.config import load_config
from retrocam.display import HeadlessDisplayBackend
from retrocam.input import FakeInputSource, InputEvent
from retrocam.main import render_headless_screenshots
from retrocam.pipeline import ProcessingWorker
from retrocam.storage import StorageDB, StorageManager
from retrocam.ui import AppScreen


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_ui_state_machine_and_input_flow(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    mgr = StorageManager(db, tmp_path / "DCIM", tmp_path / "thumbs")
    cam = FakeCameraBackend()
    disp = HeadlessDisplayBackend()
    inp = FakeInputSource()
    worker = ProcessingWorker(cfg, db)
    app = RetroCamApp(
        cfg=cfg,
        camera=cam,
        display=disp,
        input_source=inp,
        db=db,
        storage_mgr=mgr,
        worker=worker,
        shutdown_dry_run=True,
    )
    cam.start()
    worker.start()
    disp.start()
    canvas = disp.create_canvas()
    try:
        app.step_once(canvas)
        assert app.state.screen == AppScreen.LIVE

        # 'f' toggles Quick Menu
        inp.push(InputEvent(kind="key", timestamp_ns=1, key="f"))
        app.step_once(canvas)
        assert app.state.screen == AppScreen.QUICK_MENU

        # 'm' enters Manual, wheel adjusts shutter
        inp.push(InputEvent(kind="key", timestamp_ns=2, key="m"))
        app.step_once(canvas)
        assert app.state.screen == AppScreen.MANUAL
        before_shutter = app.state.shutter_us
        inp.push(InputEvent(kind="wheel", timestamp_ns=3, delta=1))
        app.step_once(canvas)
        assert app.state.shutter_us != before_shutter

        # 'space' triggers shutter capture
        inp.push(InputEvent(kind="key", timestamp_ns=4, key="space"))
        app.step_once(canvas)
        assert app.wait_capture_idle(timeout=5.0)
        assert db.count_photos() == 1
    finally:
        worker.stop()
        cam.stop()
        disp.stop()
        db.close()


def test_headless_screenshots_all_screens(tmp_path: Path) -> None:
    files = render_headless_screenshots(REPO_ROOT / "config", tmp_path / "shots")
    assert len(files) == 18
    for f in files:
        assert f.exists() and f.stat().st_size > 1000
