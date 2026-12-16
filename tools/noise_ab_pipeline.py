"""A/B the still pipeline on the real camera: old settings vs the cleaning stage.

Stop the retrocam service first. Writes into OUT_DIR (not ~/DCIM), using the
real Picamera2 backend and ProcessingWorker, back to back on the same scene:

  old_*  : previous capture path (first frame after the mode switch, auto exposure
           running, ISP sharpen 1.25), no cleaning, 5 MP
  new_*  : cleaning stage as configured (2 MP), unfiltered + cleaned originals saved

    PYTHONPATH=src python3 tools/noise_ab_pipeline.py OUT_DIR [LOOK]
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import sys
import time

from retrocam.camera import Picamera2Backend, build_scene_controls
from retrocam.config import load_config
from retrocam.looks.registry import apply_look_pipeline
from retrocam.pipeline import CaptureJob, ProcessingWorker
from retrocam.storage import StorageDB, allocate_photo_paths


def _use_old_capture_path(cam: Picamera2Backend) -> None:
    """Reproduce the capture path before the exposure lock, for a fair A/B."""

    def build(save_dng: bool, preview_meta=None):  # noqa: ANN001
        s = cam._settings.still
        cam._still_lock = None
        return cam._picam.create_still_configuration(
            main={"size": (s.width, s.height), "format": s.pixel_format},
            buffer_count=s.buffer_count,
            transform=cam._build_transform(),
            controls={"NoiseReductionMode": 2, "Sharpness": 1.25},
        )

    cam._build_still_config = build  # type: ignore[method-assign]
    cam._settled_still_request = lambda lock: (cam._picam.capture_request(), 0)  # type: ignore[method-assign]


def run(out: Path, look: str) -> None:
    repo = Path(__file__).resolve().parents[1]
    cfg = load_config(repo / "config")
    if out.exists():
        shutil.rmtree(out)
    (out / "DCIM").mkdir(parents=True)
    db = StorageDB(out / "ab.db")

    old_clean = replace(cfg.camera.still.clean, enabled=False, ev_bias=0.0, isp_sharpness=1.25)
    old_cam = replace(cfg.camera, still=replace(cfg.camera.still, clean=old_clean))
    variants = [("old", replace(cfg, camera=old_cam), "5mp"), ("new", cfg, "2mp")]

    report: dict[str, dict] = {}
    base_dt = datetime.now().replace(microsecond=0)
    for idx, (name, vcfg, size) in enumerate(variants):
        cam = Picamera2Backend(vcfg.camera)
        if name == "old":
            _use_old_capture_path(cam)
        worker = ProcessingWorker(vcfg, db, look_hook=apply_look_pipeline)
        worker.start()
        cam.start()
        try:
            deadline = time.monotonic() + 6.0
            while cam.get_latest_frame() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            cam.set_controls(build_scene_controls(vcfg.scenes["auto"], vcfg.camera, cam.capabilities.controls))
            time.sleep(2.0)  # let AE/AWB settle
            for look_id in ("none", look):
                dt = base_dt + timedelta(seconds=idx * 10 + (5 if look_id != "none" else 0))
                paths = allocate_photo_paths(out / "DCIM", out / "thumbs", now=dt, clock_synced=True)
                t0 = time.perf_counter()
                still = cam.capture_still(save_dng=False)
                t_cam = time.perf_counter() - t0
                worker.submit(
                    CaptureJob(
                        image_rgb=still.image_rgb, metadata=still.metadata, paths=paths,
                        captured_dt=dt, clock_unsynced=False, look_id=look_id, look_strength=1.0,
                        date_stamp=False, image_size=size, scene_mode="auto", ev=0.0, wb_label="auto",
                        zoom=1.0, mild_sharpen=True, save_original=(name == "new"),
                        jpeg_quality=vcfg.camera.still.jpeg_quality, enqueue_upload=False, render_seed=7,
                    )
                )
                worker.wait_idle(60.0)
                side = json.loads(paths.sidecar_path.read_text())
                key = f"{name}_{look_id}"
                report[key] = {
                    "file": paths.jpeg_path.name,
                    "capture_sec": round(t_cam, 3),
                    "process_sec": round(worker.last_process_sec, 3),
                    "shutter_to_saved_sec": round(t_cam + worker.last_process_sec, 3),
                    "camera": side["camera"],
                    "clean_sec": side["settings"].get("clean_sec"),
                    "size": [side["files"]["width"], side["files"]["height"]],
                    "unfiltered": side["files"].get("unfiltered"),
                    "original": side["files"].get("original"),
                }
                print(key, json.dumps(report[key]))
        finally:
            worker.stop()
            cam.stop()
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "instant600")
