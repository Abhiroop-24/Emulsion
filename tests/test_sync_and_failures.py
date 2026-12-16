from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import numpy as np
from PIL import Image

from retrocam.app import RetroCamApp
from retrocam.camera import FakeCameraBackend, make_fixture_scene
from retrocam.config import load_config
from retrocam.config.schema import SyncSettings
from retrocam.display import HeadlessDisplayBackend
from retrocam.input import FakeInputSource, InputEvent
from retrocam.pipeline import CaptureJob, ProcessingWorker
from retrocam.storage import StorageDB, StorageManager, allocate_photo_paths
from retrocam.sync import CliRcloneRunner, RcloneSyncWorker, RemoteFileInfo
from retrocam.ui import AppScreen


REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_sample_jpeg(path: Path) -> tuple[int, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(make_fixture_scene(160, 120)).save(path, format="JPEG", quality=90)
    data = path.read_bytes()
    return len(data), hashlib.sha256(data).hexdigest()


class FlakyRcloneRunner:
    """Simulates Wi-Fi offline / flapping mid-upload before succeeding."""

    def __init__(self, fail_times: int = 2) -> None:
        self.fail_times = fail_times
        self.calls = 0

    def is_remote_configured(self, remote_name: str) -> bool:
        return True

    def upload_file(self, local_path: Path, remote_spec: str, bwlimit_kbps: int) -> tuple[bool, str]:
        self.calls += 1
        if self.calls <= self.fail_times:
            return False, "network timeout (simulated Wi-Fi drop)"
        return True, ""

    def stat_remote(self, remote_spec: str) -> RemoteFileInfo | None:
        return RemoteFileInfo(size=self._last_size, md5=self._last_md5)

    def set_expected(self, path: Path) -> None:
        data = path.read_bytes()
        self._last_size = len(data)
        self._last_md5 = hashlib.md5(data).hexdigest()


def _seed_photo(db: StorageDB, tmp_path: Path, name: str = "IMG_20261215_210000.jpg") -> tuple[int, Path, Path]:
    jpg = tmp_path / "DCIM" / "2026-12-15" / name
    sidecar = jpg.with_suffix(".json")
    thumb = tmp_path / "thumbs" / f"{jpg.stem}_thumb.jpg"
    thumb.parent.mkdir(parents=True, exist_ok=True)
    thumb.write_bytes(b"\xff\xd8\xff\xd9")
    size, sha = _make_sample_jpeg(jpg)
    sidecar.write_text(json.dumps({"sync": {"status": "pending"}}), encoding="utf-8")
    pid = db.insert_photo(
        filename=name,
        rel_path=f"2026-12-15/{name}",
        abs_path=str(jpg),
        thumb_path=str(thumb),
        dng_path=None,
        orig_path=None,
        sidecar_path=str(sidecar),
        captured_at="2026-12-15T21:00:00",
        clock_unsynced=False,
        width=160,
        height=120,
        size_bytes=size,
        sha256=sha,
        look_id="none",
        look_strength=1.0,
        scene_mode="auto",
        iso=100,
        shutter_us=16667,
        ev=0.0,
        wb_label="auto",
        zoom=1.0,
        enqueue_upload=True,
    )
    return pid, jpg, sidecar


def test_wifi_flapping_backoff_and_recovery(tmp_path: Path) -> None:
    db = StorageDB(tmp_path / "retrocam.db")
    pid, jpg, sidecar = _seed_photo(db, tmp_path)
    runner = FlakyRcloneRunner(fail_times=2)
    runner.set_expected(jpg)
    settings = SyncSettings(True, "gdrive", "RetroCam", 512, 1, False)
    worker = RcloneSyncWorker(settings, db, runner=runner, connectivity=lambda: True)

    try:
        # Attempt 1 & 2 fail (Wi-Fi flapping)
        assert worker.process_once(now_ts=100.0)
        assert db.get_photo(pid).sync_status == "failed"
        assert worker.process_once(now_ts=101.0) is False  # Backoff prevents immediate retry
        assert worker.process_once(now_ts=106.1) is True   # 5 s +/-20% elapsed -> 2nd attempt fails
        assert worker.process_once(now_ts=124.2) is True   # 15 s +/-20% elapsed -> 3rd succeeds & verifies
        assert db.get_photo(pid).sync_status == "synced"
        assert json.loads(sidecar.read_text())["sync"]["status"] == "synced"
        assert jpg.exists()  # delete_after_upload=False never deletes local photo
    finally:
        db.close()


def test_offline_waits_without_using_retries_and_resumes(tmp_path: Path) -> None:
    db = StorageDB(tmp_path / "retrocam.db")
    pid, jpg, _ = _seed_photo(db, tmp_path)
    runner = FlakyRcloneRunner(fail_times=1)
    runner.set_expected(jpg)
    net = {"up": True}
    settings = SyncSettings(True, "gdrive", "RetroCam", 512, 1, False)
    worker = RcloneSyncWorker(settings, db, runner=runner, connectivity=lambda: net["up"])
    try:
        assert worker.process_once(now_ts=100.0)  # first attempt fails: backoff 5 s
        net["up"] = False
        for t in (110.0, 200.0, 5000.0, 50000.0):  # hours offline
            assert worker.process_once(now_ts=t) is False
        assert worker.online is False and runner.calls == 1
        with sqlite3.connect(tmp_path / "retrocam.db") as c:
            assert c.execute("SELECT attempts FROM upload_queue").fetchone()[0] == 1
        net["up"] = True
        assert worker.process_once(now_ts=50001.0) is False  # waits for the 30 s recheck
        assert worker.process_once(now_ts=50031.0) is True  # back online: uploads at once
        assert worker.online and db.get_photo(pid).sync_status == "synced"
    finally:
        db.close()


def test_backoff_schedule_grows_to_15_minutes() -> None:
    from retrocam.sync import compute_backoff_sec

    assert [compute_backoff_sec(a) for a in range(8)] == [5, 15, 45, 120, 300, 600, 900, 900]
    for _ in range(50):
        assert 720 <= compute_backoff_sec(20, jitter=0.2) <= 1080


def test_real_rclone_cli_end_to_end(tmp_path: Path) -> None:
    db = StorageDB(tmp_path / "retrocam.db")
    pid, jpg, sidecar = _seed_photo(db, tmp_path)
    remote_dir = tmp_path / "mock_gdrive"
    remote_dir.mkdir(parents=True, exist_ok=True)
    settings = SyncSettings(True, str(remote_dir), "RetroCam", 512, 1, False)
    worker = RcloneSyncWorker(settings, db, runner=CliRcloneRunner())
    try:
        assert worker.process_once(now_ts=time.time())
        rec = db.get_photo(pid)
        assert rec is not None and rec.sync_status == "synced"
        uploaded = remote_dir / "RetroCam" / "2026-12-15" / jpg.name
        assert uploaded.exists() and uploaded.read_bytes() == jpg.read_bytes()
        assert json.loads(sidecar.read_text())["sync"]["status"] == "synced"
    finally:
        db.close()


def test_corrupted_file_in_queue_marks_permanent_failure(tmp_path: Path) -> None:
    db = StorageDB(tmp_path / "retrocam.db")
    pid, jpg, _ = _seed_photo(db, tmp_path)
    # Truncate JPEG mid-file after queuing
    jpg.write_bytes(b"\xff\xd8\xff\xe0CORRUPT")
    runner = FlakyRcloneRunner(fail_times=0)
    settings = SyncSettings(True, "gdrive", "RetroCam", 512, 1, False)
    worker = RcloneSyncWorker(settings, db, runner=runner, connectivity=lambda: True)
    try:
        assert worker.process_once(now_ts=100.0)
        assert db.get_photo(pid).sync_status == "error"
        assert runner.calls == 0  # Never uploads corrupt data
        assert worker.process_once(now_ts=10000.0) is False  # Does not loop endlessly
    finally:
        db.close()


def test_camera_missing_and_disk_full_and_rapid_shutter(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    mgr = StorageManager(db, tmp_path / "DCIM", tmp_path / "thumbs", critical_space_mb=999_999_999)
    cam = FakeCameraBackend(fail_open=True)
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
        # 1. Camera missing at boot -> ERROR screen cleanly, never crashes
        app.step_once(canvas)
        assert app.state.screen == AppScreen.ERROR

        # 2. Recover camera
        cam.fail_open = False
        inp.push(InputEvent(kind="click", timestamp_ns=1, pos=(180, 310), button=1))  # RETRY CAMERA
        app.step_once(canvas)
        assert app.state.screen == AppScreen.LIVE

        # 3. Disk nearly full -> refuses capture without deleting existing unsynced photos
        _seed_photo(db, tmp_path, "IMG_UNSYNCED.jpg")
        inp.push(InputEvent(kind="key", timestamp_ns=2, key="space"))
        app.step_once(canvas)
        assert "critically full" in (app.state.active_toast() or "").lower()
        assert db.count_photos() == 1

        # 4. Rapid shutter mashing when disk has space
        mgr.critical_space_mb = 1
        app.state.burst_count = 1
        for i in range(10):
            app.handle_event(InputEvent(kind="key", timestamp_ns=10 + i, key="space"))
            time.sleep(0.02)
        assert app.wait_capture_idle(timeout=5.0)
        assert db.count_photos() >= 2
    finally:
        worker.stop()
        cam.stop()
        disp.stop()
        db.close()


def test_kill_minus_9_mid_write_leaves_clean_wal_and_no_corrupt_jpegs(tmp_path: Path) -> None:
    child_script = tmp_path / "kill9_child.py"
    child_script.write_text(
        f"""
import sys, time
sys.path.insert(0, {str(REPO_ROOT / 'src')!r})
from datetime import datetime
from pathlib import Path
from retrocam.camera import FakeCameraBackend
from retrocam.config import load_config
from retrocam.pipeline import CaptureJob, ProcessingWorker
from retrocam.storage import StorageDB, StorageManager, allocate_photo_paths

cfg = load_config({str(REPO_ROOT / 'config')!r})
root = Path({str(tmp_path)!r})
db = StorageDB(root / "retrocam.db")
mgr = StorageManager(db, root / "DCIM", root / "thumbs")
cam = FakeCameraBackend(still_size=(640, 480))
cam.start()
worker = ProcessingWorker(cfg, db)
worker.start()

# Continuously enqueue captures until parent sends SIGKILL mid-flight
for i in range(50):
    res = cam.capture_still(save_dng=False)
    dt = datetime.now()
    paths = allocate_photo_paths(mgr.dcim_dir, mgr.thumbs_dir, now=dt, clock_synced=True)
    worker.submit(CaptureJob(
        image_rgb=res.image_rgb, metadata=res.metadata, paths=paths,
        captured_dt=dt, clock_unsynced=False, look_id="none", look_strength=1.0,
        date_stamp=False, image_size="5mp", scene_mode="auto", ev=0.0, wb_label="auto",
        zoom=1.0, mild_sharpen=False, save_original=False, jpeg_quality=92, enqueue_upload=True,
    ))
    if i == 2:
        (root / "READY").write_text("1")
    time.sleep(0.05)
""",
        encoding="utf-8",
    )

    proc = subprocess.Popen([sys.executable, str(child_script)])
    try:
        deadline = time.monotonic() + 10.0
        while not (tmp_path / "READY").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.08)
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5.0)
    except Exception:
        proc.kill()
        raise

    # Verify SQLite WAL integrity_check passes and all non-.tmp JPEGs are structurally intact
    conn = sqlite3.connect(str(tmp_path / "retrocam.db"))
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    conn.close()
    assert integrity == "ok"

    db2 = StorageDB(tmp_path / "retrocam.db")
    try:
        for jpg in (tmp_path / "DCIM").rglob("*.jpg"):
            data = jpg.read_bytes()
            assert data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9"
    finally:
        db2.close()
