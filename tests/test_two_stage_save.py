"""Quick cleaned JPEG first, Look render replaces it in the background."""

from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time

from PIL import Image
import pytest

from retrocam.camera import FakeCameraBackend
from retrocam.config import load_config
from retrocam.looks import apply_look_pipeline
from retrocam.pipeline import CaptureJob, ProcessingWorker
from retrocam.storage import StorageDB, allocate_photo_paths

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _no_dir_fsync(monkeypatch):
    # Windows cannot open a directory for fsync; the Pi run keeps the real one
    import os

    if os.name == "nt":
        import retrocam.storage.atomic as at

        monkeypatch.setattr(at, "fsync_dir", lambda d: None)


def _job(tmp_path: Path, look_id: str = "instant600", minute: int = 0, seed: int = 7) -> CaptureJob:
    cam = FakeCameraBackend(still_size=(640, 480))
    cam.start()
    res = cam.capture_still()
    cam.stop()
    dt = datetime(2026, 12, 16, 10, minute, 0)
    paths = allocate_photo_paths(tmp_path / "DCIM", tmp_path / "thumbs", now=dt)
    return CaptureJob(
        image_rgb=res.image_rgb, metadata=res.metadata, paths=paths, captured_dt=dt, clock_unsynced=False,
        look_id=look_id, look_strength=1.0, date_stamp=True, image_size="vga", scene_mode="auto", ev=0.0,
        wb_label="auto", zoom=1.0, mild_sharpen=True, save_original=True, jpeg_quality=90,
        enqueue_upload=True, render_seed=seed,
    )


def _queue_rows(db_path: Path) -> list[tuple]:
    with sqlite3.connect(db_path) as c:
        return c.execute("SELECT photo_id, expected_size, expected_sha256 FROM upload_queue").fetchall()


def test_quick_jpeg_saved_first_then_look_replaces_it_and_uploads(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    gate = threading.Event()
    entered = threading.Event()

    def slow_look(*args, **kwargs):
        entered.set()
        assert gate.wait(10.0)
        return apply_look_pipeline(*args, **kwargs)

    worker = ProcessingWorker(cfg, db, look_hook=slow_look)
    worker.start()
    try:
        job = _job(tmp_path)
        assert worker.submit(job)
        assert entered.wait(10.0)  # stage 2 has started: stage 1 is done
        rec = db.list_photos()[0]
        assert rec.render_state == "pending"
        quick = job.paths.jpeg_path.read_bytes()
        assert quick[:2] == b"\xff\xd8" and quick[-2:] == b"\xff\xd9"
        assert Image.open(job.paths.jpeg_path).size == Image.open(job.paths.orig_path).size
        assert json.loads(job.paths.sidecar_path.read_text())["render"]["state"] == "pending"
        assert _queue_rows(tmp_path / "retrocam.db") == []  # the quick version is never uploaded
        assert worker.saving_count == 0 and worker.rendering_count == 1 and worker.pending_count == 1

        gate.set()
        assert worker.wait_idle(timeout=20.0)
        final = job.paths.jpeg_path.read_bytes()
        assert final != quick
        rec = db.list_photos()[0]
        assert rec.render_state == "done"
        sc = json.loads(job.paths.sidecar_path.read_text())
        assert sc["render"]["state"] == "done" and sc["render"]["render_sec"] > 0
        sha = hashlib.sha256(final).hexdigest()
        assert sc["files"]["sha256"] == sha == rec.sha256
        assert _queue_rows(tmp_path / "retrocam.db") == [(rec.id, len(final), sha)]
        # the instant frame changed the aspect ratio: the thumbnail follows the final image
        tw, th = Image.open(job.paths.thumb_path).size
        fw, fh = Image.open(job.paths.jpeg_path).size
        assert abs(tw / th - fw / fh) < 0.05
    finally:
        gate.set()
        worker.stop()
        db.close()


def test_new_capture_is_saved_while_a_look_is_still_rendering(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    gate = threading.Event()
    rendering = threading.Event()

    def look(*a, **k):
        rendering.set()
        assert gate.wait(20.0)
        return apply_look_pipeline(*a, **k)

    worker = ProcessingWorker(cfg, db, look_hook=look)
    worker.start()
    try:
        assert worker.submit(_job(tmp_path, minute=0, seed=1))
        assert rendering.wait(10.0)  # first photo's Look is now stuck mid-render
        for i in (1, 2):
            assert worker.submit(_job(tmp_path, minute=i, seed=i + 1))
        deadline = time.monotonic() + 10.0
        while worker.saving_count and time.monotonic() < deadline:
            time.sleep(0.02)
        assert worker.saving_count == 0  # both new photos saved without waiting for the render
        assert len(db.list_photos()) == 3
        assert worker.rendering_count == 3
        gate.set()
        assert worker.wait_idle(timeout=30.0)
        assert all(r.render_state == "done" for r in db.list_photos())
    finally:
        gate.set()
        worker.stop()
        db.close()


def test_render_interrupted_by_crash_is_redone_at_next_start(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    w1 = ProcessingWorker(cfg, db, look_hook=apply_look_pipeline)
    w1._push_render = lambda task: None  # type: ignore[method-assign]  # "power cut" after stage 1
    w1.start()
    job = _job(tmp_path)
    assert w1.submit(job)
    deadline = threading.Event()
    for _ in range(200):
        if db.list_photos():
            break
        deadline.wait(0.05)
    w1.stop()
    quick = job.paths.jpeg_path.read_bytes()
    assert db.list_pending_renders()

    w2 = ProcessingWorker(cfg, db, look_hook=apply_look_pipeline)
    w2.start()
    try:
        assert w2.wait_idle(timeout=20.0)
        assert not db.list_pending_renders()
        final = job.paths.jpeg_path.read_bytes()
        assert final != quick
        sc = json.loads(job.paths.sidecar_path.read_text())
        assert sc["render"]["state"] == "done"
        assert len(_queue_rows(tmp_path / "retrocam.db")) == 1
    finally:
        w2.stop()
        db.close()


def test_failed_render_keeps_and_uploads_the_cleaned_photo(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")

    def broken(*a, **k):
        raise RuntimeError("LUT exploded")

    worker = ProcessingWorker(cfg, db, look_hook=broken)
    worker.start()
    try:
        job = _job(tmp_path)
        assert worker.submit(job)
        assert worker.wait_idle(timeout=20.0)
        rec = db.list_photos()[0]
        assert rec.render_state == "done"
        sc = json.loads(job.paths.sidecar_path.read_text())
        assert sc["render"]["state"] == "failed" and "LUT exploded" in sc["render"]["error"]
        data = job.paths.jpeg_path.read_bytes()
        assert _queue_rows(tmp_path / "retrocam.db") == [(rec.id, len(data), hashlib.sha256(data).hexdigest())]
    finally:
        worker.stop()
        db.close()


def test_no_look_and_no_stamp_is_a_single_stage(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    worker = ProcessingWorker(cfg, db, look_hook=apply_look_pipeline)
    worker.start()
    try:
        job = _job(tmp_path, look_id="none")
        job.date_stamp = False
        assert worker.submit(job)
        assert worker.wait_idle(timeout=20.0)
        rec = db.list_photos()[0]
        assert rec.render_state == "done"
        assert json.loads(job.paths.sidecar_path.read_text())["render"]["render_sec"] is None
        assert not job.paths.orig_path.exists()  # no Look: the main JPEG is the cleaned original
        assert len(_queue_rows(tmp_path / "retrocam.db")) == 1
    finally:
        worker.stop()
        db.close()
