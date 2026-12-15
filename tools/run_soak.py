"""Sustained live-view + periodic capture/look soak benchmark on real Pi hardware."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import time
import pygame

from retrocam.app import RetroCamApp
from retrocam.camera import Picamera2Backend
from retrocam.config import load_config
from retrocam.display import SdlDisplayBackend
from retrocam.input import FakeInputSource, InputEvent
from retrocam.looks import apply_look_pipeline, apply_preview_look
from retrocam.pipeline import ProcessingWorker
from retrocam.storage import StorageDB, StorageManager
from retrocam.system import SystemMonitor


def rss_mb() -> float:
    with open("/proc/self/status", "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return 0.0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--sample-every", type=int, default=30)
    parser.add_argument("--capture-every", type=int, default=60)
    parser.add_argument("--out-dir", type=Path, default=Path("/tmp/retrocam_audit/soak"))
    args = parser.parse_args()

    repo = Path(__file__).resolve().parents[1]
    cfg = load_config(repo / "config")
    if args.out_dir.exists():
        shutil.rmtree(args.out_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    db = StorageDB(args.out_dir / "soak.db")
    mgr = StorageManager(db, args.out_dir / "DCIM", args.out_dir / "thumbs")
    cam = Picamera2Backend(cfg.camera)
    disp = SdlDisplayBackend(
        logical_size=(cfg.app.logical_width, cfg.app.logical_height),
        fullscreen=True,
        hide_cursor=True,
    )
    inp = FakeInputSource()
    worker = ProcessingWorker(cfg, db, look_hook=apply_look_pipeline)
    monitor = SystemMonitor(mgr.dcim_dir)
    app = RetroCamApp(
        cfg=cfg,
        camera=cam,
        display=disp,
        input_source=inp,
        db=db,
        storage_mgr=mgr,
        worker=worker,
        monitor=monitor,
        preview_look_fn=apply_preview_look,
        shutdown_dry_run=True,
    )

    cam.start()
    if cam.status.connected:
        app.apply_camera_controls()
    worker.start()
    monitor.start()
    disp.start()

    canvas = disp.create_canvas()
    clock = pygame.time.Clock()

    csv_path = args.out_dir / "soak.csv"
    looks = ["none", "instant600_warm", "digicam_2003", "classic_400"]
    look_i = 0

    t0 = time.monotonic()
    last_sample = t0
    last_cap = t0
    ui_frames = 0
    window_t0 = t0
    samples: list[dict[str, object]] = []

    try:
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["elapsed_s", "ui_fps", "cam_fps", "rss_mb", "temp_c", "throttled_hex", "saved_count", "look"])
            while (time.monotonic() - t0) < args.seconds:
                now = time.monotonic()
                if now - last_cap >= args.capture_every:
                    last_cap = now
                    look_i = (look_i + 1) % len(looks)
                    app.state.look_id = looks[look_i]
                    app.state.date_stamp = (looks[look_i] in ("polaroid_600", "digicam_2k"))
                    inp.push(InputEvent(kind="key", timestamp_ns=time.monotonic_ns(), key="space"))

                app.step_once(canvas)
                ui_frames += 1

                if now - last_sample >= args.sample_every:
                    el_win = now - window_t0
                    ui_fps = ui_frames / max(0.1, el_win)
                    ui_frames = 0
                    window_t0 = now
                    last_sample = now

                    stats = monitor.get_stats()
                    rss = rss_mb()
                    throt = subprocess.check_output(["vcgencmd", "get_throttled"], text=True).strip().split("=")[-1]
                    row = [
                        int(round(now - t0)),
                        round(ui_fps, 2),
                        round(cam.status.measured_fps, 2),
                        round(rss, 1),
                        round(stats.cpu_temp_c or 0.0, 1),
                        throt,
                        worker.total_saved,
                        app.state.look_id,
                    ]
                    writer.writerow(row)
                    fh.flush()
                    samples.append(
                        {
                            "t": row[0],
                            "ui_fps": row[1],
                            "cam_fps": row[2],
                            "rss": row[3],
                            "temp": row[4],
                            "throt": row[5],
                            "saved": row[6],
                        }
                    )
                    print(f"SOAK t={row[0]:4d}s | ui={row[1]:5.1f}fps cam={row[2]:5.1f}fps | rss={row[3]:5.1f}MB | temp={row[4]:4.1f}C | throt={row[5]} | saved={row[6]}", flush=True)

                clock.tick(cfg.app.target_fps)
    finally:
        app.wait_capture_idle(timeout=15.0)
        app.stop()

    if samples:
        rss_vals = [float(s["rss"]) for s in samples]
        fps_vals = [float(s["ui_fps"]) for s in samples]
        temp_vals = [float(s["temp"]) for s in samples]
        throts = sorted({str(s["throt"]) for s in samples})
        print(
            f"\nSOAK SUMMARY ({len(samples)} samples): "
            f"RSS min/max={min(rss_vals):.1f}/{max(rss_vals):.1f}MB (delta={rss_vals[-1]-rss_vals[0]:+.1f}MB) | "
            f"UI FPS min/avg={min(fps_vals):.1f}/{sum(fps_vals)/len(fps_vals):.1f} | "
            f"Temp max={max(temp_vals):.1f}C | throttled_set={throts} | saved={worker.total_saved}",
            flush=True,
        )
    (args.out_dir / "DONE").write_text(datetime.now().isoformat(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
