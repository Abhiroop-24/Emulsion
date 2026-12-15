"""Look catalogue, 5MP pipeline hook, and ultra-fast live-view preview approximation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import numpy as np
from PIL import Image, ImageEnhance

from retrocam.looks.effects import (
    apply_digicam_2000s,
    apply_fade_blacks,
    apply_film_grain,
    apply_polaroid_frame,
    apply_soft_bloom,
    apply_vignette,
    draw_seven_segment_date_stamp,
)
from retrocam.looks.lut import apply_lut_pillow, load_cube_lut


@dataclass(frozen=True)
class LookSpec:
    id: str
    name: str
    short_label: str
    description: str
    lut_name: str | None = None
    fade_blacks: float = 0.0
    vignette: float = 0.0
    bloom: float = 0.0
    grain_sigma: float = 0.0
    mono_grain: bool = False
    polaroid_frame: bool = False
    digicam_style: bool = False


LOOK_CATALOGUE: dict[str, LookSpec] = {
    "none": LookSpec(
        id="none",
        name="None",
        short_label="NONE",
        description="Neutral calibrated sensor output.",
    ),
    "tri_x": LookSpec(
        id="tri_x",
        name="B&W (Tri-X)",
        short_label="TRI-X",
        description="Classic Kodak Tri-X 400 tonal curve with organic silver grain.",
        lut_name="tri_x.cube",
        vignette=0.18,
        grain_sigma=7.5,
        mono_grain=True,
    ),
    "bw_high": LookSpec(
        id="bw_high",
        name="B&W High-Contrast",
        short_label="B&W HC",
        description="Punchy high-contrast street monochrome with deep blacks.",
        lut_name="bw_high.cube",
        vignette=0.26,
        grain_sigma=6.0,
        mono_grain=True,
    ),
    "polaroid_600": LookSpec(
        id="polaroid_600",
        name="Polaroid 600 Warm",
        short_label="POLA 600",
        description="Warm instant-film palette, faded blacks, bloom, vignette, 1:1 instant card.",
        lut_name="polaroid_600.cube",
        fade_blacks=0.07,
        vignette=0.28,
        bloom=0.25,
        grain_sigma=5.0,
        polaroid_frame=True,
    ),
    "polaroid_exp": LookSpec(
        id="polaroid_exp",
        name="Polaroid Cool/Expired",
        short_label="POLA EXP",
        description="Expired instant-film cyan/magenta cast, soft bloom, vignette, 1:1 card.",
        lut_name="polaroid_exp.cube",
        fade_blacks=0.10,
        vignette=0.34,
        bloom=0.28,
        grain_sigma=6.5,
        polaroid_frame=True,
    ),
    "faded_film": LookSpec(
        id="faded_film",
        name="Faded Film",
        short_label="FADED",
        description="Lifted matte blacks, gentle analog pastel tones, subtle vignette and grain.",
        lut_name="faded_film.cube",
        fade_blacks=0.11,
        vignette=0.20,
        bloom=0.12,
        grain_sigma=5.0,
    ),
    "digicam_2k": LookSpec(
        id="digicam_2k",
        name="Digicam-2000s",
        short_label="DIGI 2K",
        description="Punchy 2000s CCD contrast/saturation, highlight bloom, and orange 7-seg stamp.",
        digicam_style=True,
    ),
}

_LUTS_DIR = Path(__file__).resolve().parents[3] / "assets" / "luts"


def apply_look_pipeline(
    img: Image.Image,
    look_id: str,
    strength: float,
    captured_dt: datetime,
    date_stamp: bool,
    *,
    polaroid_frame: bool = True,
    luts_dir: Path | None = None,
) -> Image.Image:
    """Apply full-resolution look + effects + frame + date stamp."""
    spec = LOOK_CATALOGUE.get(look_id, LOOK_CATALOGUE["none"])
    s = max(0.0, min(1.0, float(strength)))
    work = img

    if spec.id != "none" and s > 0.0:
        if spec.lut_name:
            lut_path = (luts_dir or _LUTS_DIR) / spec.lut_name
            if lut_path.exists():
                lut = load_cube_lut(lut_path)
                work = apply_lut_pillow(work, lut, strength=s)
        if spec.digicam_style:
            work = apply_digicam_2000s(work, strength=s)
        if spec.fade_blacks > 0.0:
            work = apply_fade_blacks(work, spec.fade_blacks * s)
        if spec.bloom > 0.0:
            work = apply_soft_bloom(work, amount=spec.bloom * s)
        if spec.vignette > 0.0:
            work = apply_vignette(work, amount=spec.vignette * s)
        if spec.grain_sigma > 0.0:
            work = apply_film_grain(work, sigma=spec.grain_sigma * s, monochrome=spec.mono_grain)

    if spec.polaroid_frame and polaroid_frame:
        work = apply_polaroid_frame(work, captured_dt, show_caption=date_stamp)
    elif date_stamp:
        stamp_col = (240, 240, 240) if spec.mono_grain else (255, 118, 22)
        work = draw_seven_segment_date_stamp(work, captured_dt, color=stamp_col)
    return work


_PREVIEW_POINT_TABLES: dict[tuple[str, int], list[int]] = {}


def _get_preview_point_table(look_id: str, strength: float) -> list[int]:
    s_q = int(round(strength * 20))
    key = (look_id, s_q)
    cached = _PREVIEW_POINT_TABLES.get(key)
    if cached is not None:
        return cached
    s = s_q / 20.0
    tbl: list[int] = []
    if look_id == "polaroid_600":
        gains = ((1.04, 14.0), (0.98, 10.0), (0.88, 14.0))
    elif look_id == "polaroid_exp":
        gains = ((0.92, 18.0), (0.99, 16.0), (1.06, 22.0))
    elif look_id == "faded_film":
        gains = ((0.88, 20.0), (0.88, 20.0), (0.88, 20.0))
    elif look_id == "digicam_2k":
        gains = ((1.0, 0.0), (1.0, 0.0), (1.0, 0.0))
    else:
        gains = ((1.0, 0.0), (1.0, 0.0), (1.0, 0.0))

    for mul, add in gains:
        for i in range(256):
            if look_id == "digicam_2k":
                target = max(0.0, min(255.0, (i - 128.0) * 1.22 + 133.0))
            else:
                target = max(0.0, min(255.0, i * mul + add))
            v = int(round(i * (1.0 - s) + target * s))
            tbl.append(max(0, min(255, v)))
    _PREVIEW_POINT_TABLES[key] = tbl
    return tbl


def apply_preview_look(frame_rgb: np.ndarray, look_id: str, strength: float) -> np.ndarray:
    """Ultra-fast C-backed live preview look (<15ms at 640x480) so UI stays >=24fps."""
    if look_id == "none" or strength <= 0.01:
        return frame_rgb
    s = max(0.0, min(1.0, float(strength)))
    im = Image.fromarray(frame_rgb)
    if look_id in ("tri_x", "bw_high"):
        gray = im.convert("L")
        if look_id == "bw_high":
            lut = [max(0, min(255, int(round((i - 128.0) * (1.0 + 0.45 * s) + 128.0)))) for i in range(256)]
            gray = gray.point(lut)
        bw_im = gray.convert("RGB")
        if s < 0.99 and look_id == "tri_x":
            bw_im = Image.blend(im, bw_im, s)
        return np.asarray(bw_im, dtype=np.uint8)

    if look_id == "digicam_2k":
        # Single-pass C affine matrix combining saturation boost, contrast, and slight highlight lift
        sat = 1.0 + 0.32 * s
        con = 1.0 + 0.18 * s
        offset = 128.0 * (1.0 - con) + 6.0 * s
        sr, sg, sb = (1.0 - sat) * 0.299, (1.0 - sat) * 0.587, (1.0 - sat) * 0.114
        mat = (
            con * (sr + sat), con * sg, con * sb, offset,
            con * sr, con * (sg + sat), con * sb, offset,
            con * sr, con * sg, con * (sb + sat), offset,
        )
        return np.asarray(im.convert("RGB", mat), dtype=np.uint8)

    if look_id in ("polaroid_600", "polaroid_exp", "faded_film"):
        graded = im.point(_get_preview_point_table(look_id, s))
        return np.asarray(graded, dtype=np.uint8)

    return frame_rgb
