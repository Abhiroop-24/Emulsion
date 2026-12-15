"""M4 verification: benchmark every look at 5MP on Pi 3B+ and render sample contact sheet."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import subprocess
import time
import numpy as np
from PIL import Image, ImageDraw

from retrocam.looks import LOOK_CATALOGUE, apply_look_pipeline, apply_preview_look


def rss_mb() -> float:
    with open("/proc/self/status", "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return 0.0


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    luts_dir = repo / "assets" / "luts"
    out_dir = Path("/tmp/retrocam_audit/m4_looks")
    out_dir.mkdir(parents=True, exist_ok=True)

    src_path = Path("/tmp/retrocam_audit/test_default.jpg")
    base_5mp = Image.open(src_path).convert("RGB").rotate(180)
    assert base_5mp.size == (2592, 1944)
    dt = datetime(2026, 12, 15, 21, 15, 0)

    print("=== M4 5MP LOOK BENCHMARKS (2592x1944) ===")
    thumbs: list[tuple[str, Image.Image, float]] = []
    for look_id, spec in LOOK_CATALOGUE.items():
        t0 = time.perf_counter()
        res = apply_look_pipeline(base_5mp, look_id, 1.0, dt, date_stamp=True, luts_dir=luts_dir)
        el = time.perf_counter() - t0
        print(f"  {look_id:14s} ({spec.name:22s}): {el:.3f}s | out={res.size} | rss={rss_mb():.1f}MB")
        if look_id in ("polaroid_600", "polaroid_exp", "digicam_2k", "tri_x"):
            res.resize((640, int(round(640 * res.height / res.width))), Image.Resampling.BILINEAR).save(
                out_dir / f"sample_{look_id}.png"
            )
        th = res.copy()
        th.thumbnail((280, 232), Image.Resampling.BILINEAR)
        thumbs.append((spec.short_label, th, el))

    # Live preview timing at 640x480
    prev_arr = np.asarray(base_5mp.resize((640, 480), Image.Resampling.BILINEAR), dtype=np.uint8)
    print("\n=== M4 LIVE PREVIEW BENCHMARK (640x480) ===")
    for look_id in LOOK_CATALOGUE:
        t0 = time.perf_counter()
        for _ in range(10):
            _ = apply_preview_look(prev_arr, look_id, 1.0)
        ms = ((time.perf_counter() - t0) / 10.0) * 1000.0
        print(f"  preview {look_id:14s}: {ms:.2f} ms/frame")

    # Contact sheet
    cols = 4
    rows = 2
    sheet = Image.new("RGB", (cols * 320, rows * 290), (14, 14, 14))
    draw = ImageDraw.Draw(sheet)
    for idx, (lbl, th, el) in enumerate(thumbs):
        cx = (idx % cols) * 320
        cy = (idx // cols) * 290
        px = cx + (320 - th.width) // 2
        py = cy + 8 + (240 - th.height) // 2
        sheet.paste(th, (px, py))
        draw.text((cx + 12, cy + 258), f"{lbl} ({el:.2f}s @5MP)", fill=(240, 240, 240))
    sheet.save(out_dir / "looks_contact_sheet.png")
    print(
        subprocess.check_output(["vcgencmd", "measure_temp"], text=True).strip(),
        subprocess.check_output(["vcgencmd", "get_throttled"], text=True).strip(),
    )


if __name__ == "__main__":
    main()
