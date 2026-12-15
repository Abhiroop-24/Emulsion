from datetime import datetime
import json
from pathlib import Path
import sqlite3
import numpy as np
from PIL import ExifTags, Image

from retrocam.camera import FakeCameraBackend
from retrocam.config import load_config
from retrocam.pipeline import CaptureJob, ProcessingWorker, compute_luma_histogram
from retrocam.storage import StorageDB, StorageManager, allocate_photo_paths, atomic_write_bytes
from retrocam.system import parse_throttled_flags


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_atomic_paths_collision_free_and_unsynced(tmp_path: Path) -> None:
    dcim = tmp_path / "DCIM"
    thumbs = tmp_path / "thumbs"
    fixed_dt = datetime(2026, 12, 15, 20, 45, 0)
    p1 = allocate_photo_paths(dcim, thumbs, now=fixed_dt, clock_synced=True)
    p2 = allocate_photo_paths(dcim, thumbs, now=fixed_dt, clock_synced=True)
    p_unsync = allocate_photo_paths(dcim, thumbs, now=fixed_dt, clock_synced=False)
    assert p1.jpeg_path != p2.jpeg_path
    assert p1.jpeg_path.name == "IMG_20261215_204500.jpg"
    assert p2.jpeg_path.name == "IMG_20261215_204500_01.jpg"
    assert "_UNSYNC" in p_unsync.jpeg_path.name

    atomic_write_bytes(p1.jpeg_path, b"hello")
    assert p1.jpeg_path.read_bytes() == b"hello"


def test_sqlite_wal_queue_recovery_across_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "retrocam.db"
    db = StorageDB(db_path)
    pid = db.insert_photo(
        filename="IMG_1.jpg",
        rel_path="2026-12-15/IMG_1.jpg",
        abs_path=str(tmp_path / "IMG_1.jpg"),
        thumb_path=str(tmp_path / "t1.jpg"),
        dng_path=None,
        orig_path=None,
        sidecar_path=str(tmp_path / "IMG_1.json"),
        captured_at="2026-12-15T20:00:00",
        clock_unsynced=False,
        width=2592,
        height=1944,
        size_bytes=12345,
        sha256="abc",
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
    job = db.claim_next_upload()
    assert job is not None and job.photo_id == pid
    db.close()

    # Reopen simulates restart after crash mid-upload: in_progress must reset to pending
    db2 = StorageDB(db_path)
    mode = sqlite3.connect(str(db_path)).execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
    reclaimed = db2.claim_next_upload()
    assert reclaimed is not None and reclaimed.id == job.id
    db2.close()


def test_processing_worker_saves_exif_sidecar_dng_and_thumb(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    mgr = StorageManager(db, tmp_path / "DCIM", tmp_path / "thumbs")
    cam = FakeCameraBackend(still_size=(640, 480))
    cam.start()
    worker = ProcessingWorker(cfg, db)
    worker.start()

    try:
        dng_tmp = tmp_path / "tmp_raw.dng"
        res = cam.capture_still(save_dng=True, dng_temp_path=dng_tmp)
        paths = allocate_photo_paths(mgr.dcim_dir, mgr.thumbs_dir, now=datetime(2026, 12, 15, 21, 0, 0))
        job = CaptureJob(
            image_rgb=res.image_rgb,
            metadata=res.metadata,
            paths=paths,
            captured_dt=datetime(2026, 12, 15, 21, 0, 0),
            clock_unsynced=False,
            look_id="none",
            look_strength=1.0,
            date_stamp=False,
            image_size="5mp",
            scene_mode="auto",
            ev=0.0,
            wb_label="auto",
            zoom=1.0,
            mild_sharpen=True,
            save_original=False,
            jpeg_quality=92,
            enqueue_upload=True,
            dng_temp_path=res.dng_temp_path,
        )
        assert worker.submit(job)
        assert worker.wait_idle(timeout=5.0)
        assert paths.jpeg_path.exists()
        assert paths.dng_path.exists()
        assert paths.thumb_path.exists()
        assert paths.sidecar_path.exists()

        side = json.loads(paths.sidecar_path.read_text())
        assert side["settings"]["look"] == "none"
        assert side["files"]["dng"] == str(paths.dng_path)

        with Image.open(paths.jpeg_path) as im:
            exif = im.getexif()
            assert exif[ExifTags.Base.Software] == f"RetroCam {cfg.app.version}"
            assert exif[ExifTags.Base.Orientation] == 1
            ifd = exif.get_ifd(0x8769)
            assert ExifTags.Base.DateTimeOriginal in ifd
            assert ifd[ExifTags.Base.ISOSpeedRatings] == 100

        assert mgr.db.count_photos() == 1
        assert mgr.delete_photo_and_files(1)
        assert not paths.jpeg_path.exists()
        assert mgr.db.count_photos() == 0
    finally:
        worker.stop()
        cam.stop()
        db.close()


def test_histogram_and_throttle_parser() -> None:
    arr = np.full((240, 320, 3), 128, dtype=np.uint8)
    h = compute_luma_histogram(arr, bins=64)
    assert h.shape == (64,)
    assert float(h.max()) == 1.0

    raw, uv, th, uvh, thh = parse_throttled_flags("throttled=0x50005")
    assert raw == 0x50005
    assert uv and th and uvh and thh
