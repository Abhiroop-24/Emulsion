from pathlib import Path
import json

from retrocam.app import RetroCamApp
from retrocam.camera import FakeCameraBackend
from retrocam.config import load_config
from retrocam.display import HeadlessDisplayBackend
from retrocam.input import FakeInputSource, InputEvent
from retrocam.looks import apply_look_pipeline
from retrocam.main import render_headless_screenshots
from retrocam.pipeline import ProcessingWorker
from retrocam.storage import StorageDB, StorageManager
from retrocam.ui import AppScreen


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_ui_state_machine_themes_presets_and_seed(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    mgr = StorageManager(db, tmp_path / "DCIM", tmp_path / "thumbs")
    cam = FakeCameraBackend()
    disp = HeadlessDisplayBackend()
    inp = FakeInputSource()
    worker = ProcessingWorker(cfg, db, look_hook=apply_look_pipeline)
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
        assert app.state.theme_mode == "dark"

        # Toggle Light Mode & back via 't'
        inp.push(InputEvent(kind="key", timestamp_ns=1, key="t"))
        app.step_once(canvas)
        assert app.state.theme_mode == "light"

        # Open Preset Carousel via 'p', select an instant preset, toggle frame off, adjust strength
        inp.push(InputEvent(kind="key", timestamp_ns=2, key="p"))
        app.step_once(canvas)
        assert app.state.screen == AppScreen.PRESETS
        app.state.look_id = "instant600_warm"
        app._dispatch_action("toggle_frames", None)
        assert not app.state.frames_enabled

        # Capture with active preset and verify sidecar stores preset_seed + pack counter ticked
        inp.push(InputEvent(kind="key", timestamp_ns=3, key="space"))
        app.step_once(canvas)
        assert app.wait_capture_idle(timeout=5.0)
        assert app.state.pack_shots_left == 7
        photos = db.list_photos()
        assert len(photos) == 1
        assert photos[0].render_seed > 0
        sidecar = json.loads(Path(photos[0].sidecar_path).read_text(encoding="utf-8"))
        assert sidecar["settings"]["preset_seed"] == photos[0].render_seed
        assert sidecar["settings"]["look"] == "instant600_warm"
        assert sidecar["settings"]["frames_enabled"] is False
    finally:
        worker.stop()
        cam.stop()
        disp.stop()
        db.close()


def test_headless_screenshots_all_screens(tmp_path: Path) -> None:
    files = render_headless_screenshots(REPO_ROOT / "config", tmp_path / "shots")
    assert len(files) == 38  # 19 screens x 2 sizes, incl. the phone-gallery QR screens and restart dialog
    for f in files:
        assert f.exists() and f.stat().st_size > 1000


def test_settings_restart_and_power_off_use_the_right_command(monkeypatch):
    """Restart and Safe power off each ask first, then run reboot / poweroff."""
    from retrocam.system import power

    calls = []

    class _Res:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(power.subprocess, "run", lambda cmd, **kw: (calls.append(cmd), _Res())[1])
    monkeypatch.setattr(power.os, "sync", lambda: None, raising=False)
    assert power.execute_safe_shutdown(reboot=True) == (True, "Restarting...")
    assert power.execute_safe_shutdown() == (True, "Shutting down...")
    assert calls == [["sudo", "-n", "systemctl", "reboot"], ["sudo", "-n", "systemctl", "poweroff"]]
    assert power.execute_safe_shutdown(dry_run=True, reboot=True) == (True, "Restart dry-run OK")
    assert len(calls) == 2
