"""Remote shutter (SIGUSR1 hook) and the boot/live-view timing log."""

import logging
import os
from pathlib import Path

import pytest

from retrocam.app import RetroCamApp, _seconds_since_boot
from retrocam.camera import FakeCameraBackend
from retrocam.config import load_config
from retrocam.display import HeadlessDisplayBackend
from retrocam.input import FakeInputSource
from retrocam.pipeline import ProcessingWorker
from retrocam.storage import StorageDB, StorageManager

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _no_dir_fsync(monkeypatch):
    if os.name == "nt":  # Windows cannot fsync a directory; the Pi keeps the real call
        import retrocam.storage.atomic as at

        monkeypatch.setattr(at, "fsync_dir", lambda d: None)


def test_request_shutter_takes_a_photo_and_live_view_is_logged(tmp_path: Path, caplog) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "r.db")
    mgr = StorageManager(db, tmp_path / "DCIM", tmp_path / "thumbs")
    cam = FakeCameraBackend()
    disp = HeadlessDisplayBackend()
    worker = ProcessingWorker(cfg, db)
    app = RetroCamApp(cfg=cfg, camera=cam, display=disp, input_source=FakeInputSource(), db=db,
                      storage_mgr=mgr, worker=worker, shutdown_dry_run=True)
    cam.start()
    worker.start()
    disp.start()
    canvas = disp.create_canvas()
    try:
        with caplog.at_level(logging.INFO, logger="retrocam.app"):
            app.step_once(canvas)
            app.step_once(canvas)
        assert sum("Live view up" in r.getMessage() for r in caplog.records) == 1  # logged once
        app.request_shutter()  # what the SIGUSR1 handler calls
        app.step_once(canvas)
        assert app.wait_capture_idle(timeout=10.0)
        photos = db.list_photos()
        assert len(photos) == 1
        assert photos[0].rel_path.split("/")[1] == "IMG_0001.jpg"
    finally:
        app.stop()
    t = _seconds_since_boot()
    assert t != t or t > 0  # NaN off Linux, positive on the Pi
