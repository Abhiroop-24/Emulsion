"""Measure real OV5647 controls & FPS for every scene bundle in config/scenes.yaml."""

from __future__ import annotations

from pathlib import Path
import time
from retrocam.camera import Picamera2Backend, build_scene_controls
from retrocam.config import load_config


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    cfg = load_config(repo / "config")
    cam = Picamera2Backend(cfg.camera)
    cam.start()
    try:
        deadline = time.monotonic() + 5.0
        while cam.get_latest_frame() is None and time.monotonic() < deadline:
            time.sleep(0.02)

        for key, scene in cfg.scenes.items():
            ctrls = build_scene_controls(scene, cfg.camera, cam.capabilities.controls)
            cam.set_controls(ctrls)
            time.sleep(0.8)  # let AE/AWB settle
            last_id = cam.status.last_frame_id
            t0 = time.perf_counter()
            frames = 0
            while time.perf_counter() - t0 < 1.2:
                pkt = cam.get_latest_frame()
                if pkt and pkt.frame_id != last_id:
                    last_id = pkt.frame_id
                    frames += 1
                time.sleep(0.005)
            el = time.perf_counter() - t0
            pkt = cam.get_latest_frame()
            meta = pkt.metadata if pkt else {}
            print(
                f"SCENE {key:10s} | fps={frames/el:4.1f} | exp={meta.get('ExposureTime')}us | "
                f"gain={meta.get('AnalogueGain', 0):.2f} | cg={tuple(round(x,2) for x in meta.get('ColourGains', ()))}"
            )
    finally:
        cam.stop()


if __name__ == "__main__":
    main()
