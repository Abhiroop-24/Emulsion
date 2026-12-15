"""M2 verification on real Pi hardware: 5MP JPEG/DNG capture, EXIF, burst, RSS, throttled."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import subprocess
import time
from PIL import ExifTags, Image

from retrocam.camera import Picamera2Backend, build_scene_controls
from retrocam.config import load_config
from retrocam.pipeline import CaptureJob, ProcessingWorker
from retrocam.storage import StorageDB, StorageManager, allocate_photo_paths
from retrocam.system import check_clock_synced


def rss_mb() -> float:
    with open("/proc/self/status", "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return 0.0


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    cfg = load_config(repo / "config")
    tmp_root = Path("/tmp/retrocam_audit/m2_test")
    if tmp_root.exists():
        import shutil
        shutil.rmtree(tmp_root)

    db = StorageDB(tmp_root / "retrocam.db")
    mgr = StorageManager(db, tmp_root / "DCIM", tmp_root / "thumbs")
    cam = Picamera2Backend(cfg.camera)
    worker = ProcessingWorker(cfg, db)
    worker.start()
    cam.start()

    try:
        deadline = time.monotonic() + 5.0
        while cam.get_latest_frame() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        cam.set_controls(build_scene_controls(cfg.scenes["auto"], cfg.camera, cam.capabilities.controls))
        time.sleep(0.4)

        # 1. Single 5MP JPEG (no DNG, target <= 2.0s)
        t0 = time.perf_counter()
        still = cam.capture_still(save_dng=False)
        t_cam = time.perf_counter() - t0
        now_dt = datetime.now()
        paths1 = allocate_photo_paths(mgr.dcim_dir, mgr.thumbs_dir, now=now_dt, clock_synced=check_clock_synced())
        worker.submit(
            CaptureJob(
                image_rgb=still.image_rgb,
                metadata=still.metadata,
                paths=paths1,
                captured_dt=now_dt,
                clock_unsynced=not check_clock_synced(),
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
                jpeg_quality=cfg.camera.still.jpeg_quality,
                enqueue_upload=False,
            )
        )
        assert worker.wait_idle(timeout=10.0)
        t_total_1 = time.perf_counter() - t0
        print(f"5MP NO-LOOK JPEG: cam_switch={t_cam:.3f}s worker={worker.last_process_sec:.3f}s TOTAL={t_total_1:.3f}s size={paths1.jpeg_path.stat().st_size}B")

        with Image.open(paths1.jpeg_path) as im:
            exif = im.getexif()
            ifd = exif.get_ifd(0x8769)
            print("EXIF check:", im.size, exif.get(ExifTags.Base.Software), exif.get(ExifTags.Base.Orientation), ifd.get(ExifTags.Base.DateTimeOriginal))

        # 2. Single 5MP JPEG + RAW DNG
        t0 = time.perf_counter()
        dng_tmp = tmp_root / "cap_tmp.dng"
        still2 = cam.capture_still(save_dng=True, dng_temp_path=dng_tmp)
        now_dt2 = datetime.now()
        paths2 = allocate_photo_paths(mgr.dcim_dir, mgr.thumbs_dir, now=now_dt2, clock_synced=check_clock_synced())
        worker.submit(
            CaptureJob(
                image_rgb=still2.image_rgb,
                metadata=still2.metadata,
                paths=paths2,
                captured_dt=now_dt2,
                clock_unsynced=not check_clock_synced(),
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
                jpeg_quality=cfg.camera.still.jpeg_quality,
                enqueue_upload=False,
                dng_temp_path=still2.dng_temp_path,
            )
        )
        assert worker.wait_idle(timeout=15.0)
        t_total_2 = time.perf_counter() - t0
        print(f"5MP JPEG+DNG: TOTAL={t_total_2:.3f}s dng_size={paths2.dng_path.stat().st_size}B")

        # 3. Burst 3 shots
        t_b0 = time.perf_counter()
        burst_paths = []
        for _ in range(3):
            s = cam.capture_still(save_dng=False)
            dt_b = datetime.now()
            pb = allocate_photo_paths(mgr.dcim_dir, mgr.thumbs_dir, now=dt_b, clock_synced=True)
            burst_paths.append(pb.jpeg_path.name)
            worker.submit(
                CaptureJob(
                    image_rgb=s.image_rgb,
                    metadata=s.metadata,
                    paths=pb,
                    captured_dt=dt_b,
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
                    jpeg_quality=cfg.camera.still.jpeg_quality,
                    enqueue_upload=False,
                )
            )
        assert worker.wait_idle(timeout=20.0)
        print(f"BURST 3x5MP: total={time.perf_counter()-t_b0:.3f}s files={burst_paths} db_count={db.count_photos()}")
        print(
            f"RSS={rss_mb():.1f}MB",
            subprocess.check_output(["vcgencmd", "measure_temp"], text=True).strip(),
            subprocess.check_output(["vcgencmd", "get_throttled"], text=True).strip(),
        )
    finally:
        worker.stop()
        cam.stop()
        db.close()


if __name__ == "__main__":
    main()
