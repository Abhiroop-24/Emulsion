"""Render every preset on one image into a labelled contact sheet, timing each render.

    PYTHONPATH=src python3 tools/contact_sheet.py INPUT.jpg OUT.png [--cols 6] [--seed 7]

Renders at the input's full size (use a cleaned 2 MP image to match the camera),
so the printed times are the real per-photo Look cost on this machine.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import time

from PIL import Image, ImageDraw, ImageFont

from retrocam.config import load_config
from retrocam.looks.registry import apply_preset_pipeline, preset_lut

REPO = Path(__file__).resolve().parents[1]
FONT_DIRS = (Path("/usr/share/fonts/opentype/inter"), Path("C:/Windows/Fonts"))


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    names = ("Inter-SemiBold.otf", "segoeuib.ttf") if bold else ("Inter-Regular.otf", "segoeui.ttf")
    for d in FONT_DIRS:
        for n in names:
            if (d / n).exists():
                return ImageFont.truetype(str(d / n), size)
    return ImageFont.load_default()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--cell", type=int, default=300)
    args = ap.parse_args()

    cfg = load_config(REPO / "config")
    src = Image.open(args.input).convert("RGB")
    dt = datetime(2026, 12, 16, 8, 41)
    ids = list(cfg.presets.ordered_ids)
    cell, pad, cap = args.cell, 14, 44
    rows = (len(ids) + args.cols - 1) // args.cols
    sheet = Image.new("RGB", (pad + args.cols * (cell + pad), 70 + rows * (cell + cap + pad)), (18, 18, 18))
    d = ImageDraw.Draw(sheet)
    f_title, f_lab, f_sub = _font(28, True), _font(17, True), _font(13)
    d.text((pad, 20), f"RetroCam looks · {len(ids)} presets · seed {args.seed} · {src.size[0]}x{src.size[1]} input",
           font=f_title, fill=(240, 240, 240))
    total = 0.0
    for i, pid in enumerate(ids):
        p = cfg.presets.presets[pid]
        t0 = time.perf_counter()
        out = apply_preset_pipeline(src, p, 1.0, dt, False, seed=args.seed)
        dt_s = time.perf_counter() - t0
        total += dt_s
        lut = preset_lut(p)
        lut_note = "no LUT" if p.lut is None else (lut.title if lut else "LUT missing")
        print(f"{pid:20s} {p.label:20s} {dt_s:6.2f}s  {out.size[0]}x{out.size[1]}  {lut_note}")
        thumb = out.copy()
        thumb.thumbnail((cell, cell), Image.Resampling.LANCZOS)
        r, c = divmod(i, args.cols)
        x = pad + c * (cell + pad)
        y = 70 + r * (cell + cap + pad)
        sheet.paste(thumb, (x + (cell - thumb.width) // 2, y + (cell - thumb.height) // 2))
        d.text((x, y + cell + 4), p.label, font=f_lab, fill=(245, 245, 245))
        d.text((x, y + cell + 25), f"{p.group_code or '-'} · {dt_s:.1f}s · {lut_note}", font=f_sub, fill=(150, 150, 150))
    sheet.save(args.output, quality=92)
    print(f"total {total:.1f}s, mean {total / len(ids):.2f}s per preset -> {args.output}")


if __name__ == "__main__":
    main()
