"""M1 live-view verification script on real Picamera2 + SDL Wayland display."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import time
import numpy as np
from PIL import Image
import pygame

from retrocam.camera import Picamera2Backend, compute_scaler_crop
from retrocam.config import load_config
from retrocam.display import SdlDisplayBackend
from retrocam.input import SdlInputSource


def rss_mb() -> float:
    with open("/proc/self/status", "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return 0.0


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    cfg = load_config(repo / "config")
    cam = Picamera2Backend(cfg.camera)
    disp = SdlDisplayBackend(
        logical_size=(cfg.app.logical_width, cfg.app.logical_height),
        fullscreen=cfg.app.fullscreen,
        hide_cursor=cfg.app.hide_cursor,
        title="RetroCam M1 Live",
    )
    inp = SdlInputSource(logical_size=(cfg.app.logical_width, cfg.app.logical_height))

    from retrocam.camera import build_scene_controls
    cam.start()
    disp.start()
    canvas = disp.create_canvas()
    font = pygame.font.SysFont("jetbrainsmono", 14)

    # Wait briefly for first camera frame, then apply AUTO scene (30fps floor)
    deadline = time.monotonic() + 5.0
    while cam.get_latest_frame() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    cam.set_controls(build_scene_controls(cfg.scenes["auto"], cfg.camera, cam.capabilities.controls))
    time.sleep(0.2)

    zooms = [1.0, 2.0, 4.0]
    zoom_idx = 0
    ui_dts: list[float] = []
    input_latencies_ms: list[float] = []
    frame_ages_ms: list[float] = []
    pending_input_ts: int | None = None
    last_frame_id = -1
    snapshot_saved = False

    t0 = time.perf_counter()
    c0 = time.process_time()
    clock = pygame.time.Clock()
    last_t = t0
    n_frames = 0
    injected_at = [0.8, 1.8, 2.8, 3.8]

    try:
        while time.perf_counter() - t0 < 5.0:
            el = time.perf_counter() - t0
            if injected_at and el >= injected_at[0]:
                injected_at.pop(0)
                ev_type = pygame.MOUSEBUTTONDOWN if len(injected_at) % 2 == 0 else pygame.MOUSEWHEEL
                if ev_type == pygame.MOUSEBUTTONDOWN:
                    pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(580, 440), button=1))
                else:
                    pygame.event.post(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1))

            for ev in inp.poll():
                if ev.kind == "quit":
                    return
                if ev.kind in ("click", "wheel", "key"):
                    pending_input_ts = ev.timestamp_ns
                    if ev.kind == "wheel" or (ev.kind == "click" and ev.pos and ev.pos[0] > 500):
                        zoom_idx = (zoom_idx + 1) % len(zooms)
                        crop = compute_scaler_crop(zooms[zoom_idx], cam.capabilities.controls.get("ScalerCrop"))
                        cam.set_controls({"ScalerCrop": crop})

            pkt = cam.get_latest_frame()
            if pkt is not None:
                surf = pygame.image.frombuffer(memoryview(pkt.frame_rgb), (640, 480), "RGB")
                canvas.blit(surf, (0, 0))
                if pkt.frame_id != last_frame_id:
                    last_frame_id = pkt.frame_id
                    frame_ages_ms.append((time.monotonic_ns() - pkt.timestamp_ns) / 1e6)
            else:
                canvas.fill((0, 0, 0))

            # Minimal M1 verification HUD bar
            pygame.draw.rect(canvas, (0, 0, 0), (0, 0, 640, 28))
            pygame.draw.rect(canvas, (0, 0, 0), (0, 448, 640, 32))
            meta = pkt.metadata if pkt else {}
            exp = meta.get("ExposureTime", 0)
            gain = meta.get("AnalogueGain", 1.0)
            txt = f"M1 LIVE  4:3  CAM:{cam.status.measured_fps:4.1f}fps  ZOOM:{zooms[zoom_idx]:.0f}x  EXP:1/{max(1,int(round(1e6/max(1,exp))))}  AG:{gain:.1f}"
            canvas.blit(font.render(txt, True, (245, 245, 245)), (10, 6))
            canvas.blit(font.render("CLICK/WHEEL: ZOOM   SPACE: SHUTTER (M2)", True, (180, 180, 180)), (10, 456))

            disp.present(canvas)
            now_ns = time.monotonic_ns()
            if pending_input_ts is not None:
                input_latencies_ms.append((now_ns - pending_input_ts) / 1e6)
                pending_input_ts = None

            if not snapshot_saved and time.perf_counter() - t0 > 2.2:
                raw = pygame.image.tostring(canvas, "RGB")
                snapshot_img = Image.frombytes("RGB", (640, 480), raw)
                snapshot_saved = True

            now = time.perf_counter()
            ui_dts.append((now - last_t) * 1000.0)
            last_t = now
            n_frames += 1
            clock.tick(30)
    finally:
        elapsed = time.perf_counter() - t0
        cpu = time.process_time() - c0
        temp = subprocess.check_output(["vcgencmd", "measure_temp"], text=True).strip()
        throt = subprocess.check_output(["vcgencmd", "get_throttled"], text=True).strip()
        cam.stop()
        disp.stop()
        if "snapshot_img" in locals():
            snapshot_img.save("/tmp/retrocam_audit/m1_live_640x480.png")
            snapshot_img.resize((320, 240), Image.Resampling.BILINEAR).save("/tmp/retrocam_audit/m1_live_320x240.png")

    da = np.array(ui_dts[2:]) if len(ui_dts) > 2 else np.array(ui_dts)
    print(f"M1 UI FPS: {n_frames/elapsed:.2f} | CAM FPS: {cam.status.measured_fps:.2f}")
    print(f"UI frame time p50={np.percentile(da,50):.1f}ms p95={np.percentile(da,95):.1f}ms max={da.max():.1f}ms")
    if input_latencies_ms:
        print(f"Input-to-screen latency ms: {[round(x, 2) for x in input_latencies_ms]} (max={max(input_latencies_ms):.2f}ms)")
    if frame_ages_ms:
        fa = np.array(frame_ages_ms)
        print(f"Camera-frame age at flip: p50={np.percentile(fa,50):.1f}ms p95={np.percentile(fa,95):.1f}ms")
    print(f"CPU={100*cpu/elapsed:.1f}% (1-core) | RSS={rss_mb():.1f}MB | {temp} | {throt}")


if __name__ == "__main__":
    main()
