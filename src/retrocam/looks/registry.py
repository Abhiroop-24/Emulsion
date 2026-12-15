"""Preset pipeline runner, live-preview LUT approximation, and preset thumbnail cache."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import numpy as np
from PIL import Image

from retrocam.config.presets_schema import PresetDefinition, PresetsCatalogue, validate_presets_dict
from retrocam.looks.artifacts import (
    apply_bloom_and_halation,
    apply_chromatic_aberration,
    apply_dust_and_scratches,
    apply_seeded_chemistry_and_leak,
    apply_seeded_grain,
    apply_softness,
    apply_tone_and_color_curve,
    apply_vignette_and_flash,
)
from retrocam.looks.frames import apply_procedural_frame, draw_seven_segment_date_stamp
from retrocam.looks.lut import CubeLut, apply_lut_pillow, load_cube_lut


_DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_LUTS_DIR = _DEFAULT_REPO_ROOT / "assets" / "luts"

# Preview cache stores tiny RGBLUT or preview point curves so live view hits >=24fps
_PREVIEW_LUT_CACHE: dict[tuple[str, int], object] = {}


def _format_stamp_text(template: str, dt: datetime) -> str:
    if "{date:" in template:
        start = template.find("{date:")
        end = template.find("}", start)
        if end != -1:
            fmt = template[start + 6 : end]
            return template[:start] + dt.strftime(fmt) + template[end + 1 :]
    return dt.strftime("%d.%m.%y")


def apply_preset_pipeline(
    img: Image.Image,
    preset: PresetDefinition,
    strength: float,
    captured_dt: datetime,
    date_stamp: bool,
    *,
    seed: int = 2026,
    frames_enabled: bool = True,
    artifacts_enabled: bool = True,
    luts_dir: Path | None = None,
) -> Image.Image:
    """Apply full preset pipeline deterministically given seed."""
    s = max(0.0, min(1.0, float(strength)))
    if preset.id == "none" and not date_stamp:
        return img

    rng = np.random.default_rng(int(seed) & 0x7FFFFFFF)
    work = img
    lut_base = luts_dir or _DEFAULT_LUTS_DIR

    # 1. Optional digicam low-res scaling cleanly applied early for speed + authentic pixel texture
    if preset.pixel_width is not None and work.size[0] > preset.pixel_width and s >= 0.25:
        pw = int(preset.pixel_width)
        ph = max(1, int(round(pw * work.size[1] / max(1, work.size[0]))))
        work = work.resize((pw, ph), Image.Resampling.BILINEAR)

    if preset.id != "none" and s > 0.001:
        # 2. Optional 3D LUT blended by preset.lut.strength * user slider
        if preset.lut is not None:
            lut_path = lut_base / preset.lut.file
            if lut_path.exists():
                lut = load_cube_lut(lut_path)
                work = apply_lut_pillow(work, lut, strength=preset.lut.strength * s)

        # 3. Tone + color grade
        work = apply_tone_and_color_curve(work, preset, strength=s)

        # 4. Optical / analog / instant artifact layers (toggleable)
        if artifacts_enabled:
            if preset.softness > 0.05:
                work = apply_softness(work, preset.softness * s)
            if preset.chromatic_aberration > 0.05:
                work = apply_chromatic_aberration(work, preset.chromatic_aberration * s)
            work = apply_vignette_and_flash(
                work,
                vignette=preset.vignette * s,
                flash_falloff=preset.flash_falloff * s,
            )
            work = apply_bloom_and_halation(
                work,
                bloom=preset.bloom * s,
                halation=preset.halation * s,
            )
            work = apply_seeded_chemistry_and_leak(work, preset, strength=s, rng=rng)
            if preset.grain.amount > 0.01:
                work = apply_seeded_grain(
                    work,
                    amount=preset.grain.amount * s,
                    grain_size=preset.grain.size,
                    mono=preset.grain.mono,
                    rng=rng,
                )
            if preset.dust_scratches > 0.02:
                work = apply_dust_and_scratches(work, preset.dust_scratches * s, rng=rng)

    # 5. Procedural frame + caption or 7-segment date stamp
    show_frame = frames_enabled and preset.frame.style != "none" and preset.id != "none"
    if show_frame:
        cap = _format_stamp_text(preset.stamp.text, captured_dt) if (date_stamp or preset.stamp.type == "caption") and preset.stamp.type != "led_7seg" else None
        if not date_stamp and preset.stamp.type == "caption":
            cap = None
        if preset.stamp.type == "led_7seg" and date_stamp:
            work = draw_seven_segment_date_stamp(work, captured_dt)
        work = apply_procedural_frame(
            work,
            preset.frame.style,
            preset.frame.tint,
            captured_dt,
            caption_text=cap,
            rng=rng,
        )
    elif date_stamp:
        if preset.stamp.type == "led_7seg":
            work = draw_seven_segment_date_stamp(work, captured_dt, color=(255, 118, 22))
        else:
            col = (240, 240, 240) if preset.grain.mono else (255, 118, 22)
            work = draw_seven_segment_date_stamp(work, captured_dt, color=col)

    return work


def apply_preview_preset(
    frame_rgb: np.ndarray,
    preset: PresetDefinition,
    strength: float,
    *,
    luts_dir: Path | None = None,
) -> np.ndarray:
    """Live-view LUT-only approximation on 1/3 stride sub-frame (~6ms on Pi 3B+; GPU/SDL scales cleanly)."""
    if preset.id == "none" or strength <= 0.01:
        return frame_rgb
    s = max(0.0, min(1.0, float(strength)))
    sub = np.ascontiguousarray(frame_rgb[::3, ::3])
    im = Image.fromarray(sub)

    if preset.lut is not None:
        lut_path = (luts_dir or _DEFAULT_LUTS_DIR) / preset.lut.file
        if lut_path.exists():
            lut: CubeLut = load_cube_lut(lut_path)
            graded_s = apply_lut_pillow(im, lut, strength=preset.lut.strength * s)
            return np.asarray(graded_s, dtype=np.uint8)

    graded_s = apply_tone_and_color_curve(im, preset, strength=s)
    return np.asarray(graded_s, dtype=np.uint8)


def apply_preview_look(
    frame_rgb: np.ndarray,
    look_id: str,
    strength: float,
    *,
    luts_dir: Path | None = None,
    catalogue: PresetsCatalogue | None = None,
) -> np.ndarray:
    """Compatibility wrapper calling apply_preview_preset on a preset id."""
    cat = catalogue or _get_default_catalogue()
    alias = {
        "tri_x": "classic_400",
        "bw_high": "hi_iso_mono",
        "polaroid_600": "instant600_warm",
        "polaroid_exp": "expired_instant",
        "faded_film": "faded_analog",
        "digicam_2k": "digicam_2003",
    }
    pid = alias.get(look_id, look_id)
    preset = cat.presets.get(pid, cat.presets["none"])
    return apply_preview_preset(frame_rgb, preset, strength, luts_dir=luts_dir)


# Legacy shim for older callers/tests importing apply_look_pipeline / apply_preview_look
_LEGACY_FALLBACK_CAT: PresetsCatalogue | None = None


def _get_default_catalogue() -> PresetsCatalogue:
    global _LEGACY_FALLBACK_CAT
    if _LEGACY_FALLBACK_CAT is None:
        import yaml
        p = _DEFAULT_REPO_ROOT / "config" / "presets.yaml"
        if p.exists():
            with p.open("r", encoding="utf-8") as fh:
                _LEGACY_FALLBACK_CAT = validate_presets_dict(yaml.safe_load(fh))
        else:
            _LEGACY_FALLBACK_CAT = validate_presets_dict({"presets": [{"id": "none", "label": "Natural", "short_label": "NATURAL", "group": "Neutral", "group_code": "", "description": "Default"}]})
    return _LEGACY_FALLBACK_CAT


def apply_look_pipeline(
    img: Image.Image,
    look_id: str,
    strength: float,
    captured_dt: datetime,
    date_stamp: bool,
    *,
    seed: int = 2026,
    frames_enabled: bool = True,
    artifacts_enabled: bool = True,
    polaroid_frame: bool | None = None,
    luts_dir: Path | None = None,
    catalogue: PresetsCatalogue | None = None,
) -> Image.Image:
    """Unified entry point supporting full PresetDefinition IDs cleanly."""
    cat = catalogue or _get_default_catalogue()
    # Map legacy M4 ids gracefully if any caller passes them
    alias = {
        "tri_x": "classic_400",
        "bw_high": "hi_iso_mono",
        "polaroid_600": "instant600_warm",
        "polaroid_exp": "expired_instant",
        "faded_film": "faded_analog",
        "digicam_2k": "digicam_2003",
    }
    pid = alias.get(look_id, look_id)
    preset = cat.presets.get(pid, cat.presets["none"])
    use_frame = frames_enabled if polaroid_frame is None else polaroid_frame
    return apply_preset_pipeline(
        img,
        preset,
        strength,
        captured_dt,
        date_stamp,
        seed=seed,
        frames_enabled=use_frame,
        artifacts_enabled=artifacts_enabled,
        luts_dir=luts_dir,
    )


def render_preset_thumbnail(
    ref_img: Image.Image,
    preset: PresetDefinition,
    thumb_size: tuple[int, int] = (92, 69),
    *,
    luts_dir: Path | None = None,
) -> Image.Image:
    """Render a crisp visual thumbnail for the Preset Carousel from reference preview photo."""
    work = ref_img.copy()
    work.thumbnail((140, 105), Image.Resampling.BILINEAR)
    out = apply_preset_pipeline(
        work,
        preset,
        strength=1.0,
        captured_dt=datetime(2026, 12, 15, 16, 0, 0),
        date_stamp=False,
        seed=42,
        frames_enabled=True,
        artifacts_enabled=True,
        luts_dir=luts_dir,
    )
    out.thumbnail(thumb_size, Image.Resampling.BILINEAR)
    # Pad/letterbox cleanly to exact thumbnail box on subtle neutral card backing
    canvas = Image.new("RGB", thumb_size, (26, 26, 28))
    canvas.paste(out, ((thumb_size[0] - out.size[0]) // 2, (thumb_size[1] - out.size[1]) // 2))
    return canvas
