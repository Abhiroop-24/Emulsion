"""5-point touch calibration for the SPI panel (4 corners + centre), then a 4-point check.

Run on the Pi with the camera app stopped (it owns the panel and the touch device):

    sudo systemctl stop retrocam
    PYTHONPATH=src python3 tools/touch_calibrate.py --write
    sudo systemctl start retrocam

It draws each target on the panel; tap and hold it with a stylus/fingernail until the
cross turns into a dot. The affine matrix is fitted by least squares, then checked on
4 other points it never saw. --write stores it as spi.touch_matrix in config/app.yaml.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from statistics import median

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from retrocam.config import load_config  # noqa: E402
from retrocam.display.spi_fb_backend import SpiFramebufferBackend  # noqa: E402
from retrocam.input.evdev_touch import RawTouchReader, open_touch_device  # noqa: E402
from retrocam.input.touch_calibration import (  # noqa: E402
    apply_affine,
    calibration_targets,
    errors_px,
    fit_affine,
    verification_targets,
)
from retrocam.ui.theme import ThemeFonts, blit_text  # noqa: E402

BG, FG, DIM = (0, 0, 0), (255, 255, 255), (120, 120, 120)


def draw_screen(disp, canvas, fonts, title, sub, target=None, done=(), marks=(), held=False):
    canvas.fill(BG)
    w, h = canvas.get_size()
    blit_text(canvas, fonts.title, title, FG, center=(w // 2, h // 2 - 34))
    blit_text(canvas, fonts.caption, sub, DIM, center=(w // 2, h // 2 - 10), max_w=w - 60)
    for p in done:
        pygame.draw.circle(canvas, DIM, p, 3)
    for tgt, got in marks:
        pygame.draw.line(canvas, DIM, tgt, got, 1)
        pygame.draw.circle(canvas, FG, got, 2)
    if target is not None:
        x, y = target
        if held:
            pygame.draw.circle(canvas, FG, target, 8)
        else:
            pygame.draw.circle(canvas, FG, target, 12, 1)
            pygame.draw.line(canvas, FG, (x - 18, y), (x + 18, y), 1)
            pygame.draw.line(canvas, FG, (x, y - 18), (x, y + 18), 1)
    disp.present(canvas)


def wait_tap(reader, on_press, timeout=90.0):
    """Median raw (x, y) of one press-and-hold; samples after the first 3 settle the reading."""
    t0 = time.monotonic()
    samples: list[tuple[int, int]] = []
    pressed = False
    while time.monotonic() - t0 < timeout:
        for x, y, down in reader.read_frames():
            if down and x is not None and y is not None:
                if not pressed:
                    pressed = True
                    on_press()
                samples.append((x, y))
            elif pressed and not down:
                good = samples[3:] or samples
                if len(good) >= 2:
                    return (median(s[0] for s in good), median(s[1] for s in good))
                pressed, samples = False, []  # too short: ask again
        time.sleep(0.005)
    raise TimeoutError("no tap")


def write_matrix(app_yaml: Path, m) -> None:
    text = app_yaml.read_text(encoding="utf-8")
    vals = ", ".join(f"{v:.6g}" for v in m)
    new, n = re.subn(r"(?m)^(\s*touch_matrix:\s*)\[[^\]]*\]", lambda mo: f"{mo.group(1)}[{vals}]", text)
    if n != 1:
        raise SystemExit(f"could not find one spi.touch_matrix line in {app_yaml}")
    app_yaml.write_text(new, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[1] / "config")
    ap.add_argument("--write", action="store_true", help="store the matrix in config/app.yaml")
    args = ap.parse_args()
    cfg = load_config(args.config)
    size = (cfg.spi.width, cfg.spi.height)
    disp = SpiFramebufferBackend(size, cfg.spi.fb_device, cfg.spi.sw_rotate, set_tty_graphics=False)
    disp.start()
    fonts = ThemeFonts()
    canvas = pygame.Surface(size)
    dev = open_touch_device(cfg.spi.touch_device)
    if dev is None:
        print("no touch device", file=sys.stderr)
        return 1
    dev.grab()
    reader = RawTouchReader(dev)
    w, h = size
    try:
        targets = calibration_targets(w, h)
        raw = []
        for i, t in enumerate(targets):
            draw_screen(disp, canvas, fonts, f"Touch calibration  {i + 1} / 5",
                        "Tap and hold the cross with a stylus or fingernail", t, done=targets[:i])
            r = wait_tap(reader, lambda t=t, i=i: draw_screen(
                disp, canvas, fonts, f"Touch calibration  {i + 1} / 5", "Hold…", t, done=targets[:i], held=True))
            raw.append(r)
            print(f"target {t} raw {r}")
            time.sleep(0.25)
        m = fit_affine(raw, targets)
        fit_err = errors_px(m, raw, targets)

        checks = verification_targets(w, h)
        vraw, marks = [], []
        for i, t in enumerate(checks):
            draw_screen(disp, canvas, fonts, f"Check  {i + 1} / 4", "Tap and hold the cross again", t, marks=marks)
            r = wait_tap(reader, lambda t=t, i=i: draw_screen(
                disp, canvas, fonts, f"Check  {i + 1} / 4", "Hold…", t, marks=marks, held=True))
            vraw.append(r)
            gx, gy = apply_affine(m, *r)
            marks.append((t, (int(round(gx)), int(round(gy)))))
            time.sleep(0.25)
        ver_err = errors_px(m, vraw, checks)
        result = {
            "matrix": m,
            "fit_err_px": [round(e, 2) for e in fit_err],
            "check_err_px": [round(e, 2) for e in ver_err],
            "check_max_px": round(max(ver_err), 2),
            "check_mean_px": round(sum(ver_err) / len(ver_err), 2),
            "raw_targets": list(zip(targets, raw)),
            "raw_checks": list(zip(checks, vraw)),
        }
        ok = max(ver_err) <= 3.0
        draw_screen(disp, canvas, fonts, "Calibrated" if ok else "Check error above 3 px",
                    f"max {max(ver_err):.1f} px  ·  mean {result['check_mean_px']:.1f} px", marks=marks)
        print(json.dumps(result, indent=1))
        out = cfg.app.log_dir.parent / "touch_calibration.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=1))
        if args.write:
            write_matrix(args.config / "app.yaml", m)
            print(f"matrix written to {args.config / 'app.yaml'}")
        time.sleep(2.5)
        return 0 if ok else 3
    finally:
        try:
            dev.ungrab()
        except OSError:
            pass
        disp.stop()


if __name__ == "__main__":
    raise SystemExit(main())
