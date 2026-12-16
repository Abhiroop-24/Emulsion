"""Preset pipeline runner, live-preview LUT approximation, and preset thumbnail cache."""

from __future__ import annotations

import logging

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
from retrocam.looks.lut import CubeLut, apply_lut_pillow, get_lut, load_cube_lut


_DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[3]
log = logging.getLogger("retrocam.looks.registry")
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


_MISSING_LOGGED: set[str] = set()


def preset_lut(preset: PresetDefinition, luts_dir: Path | None = None) -> CubeLut | None:
    """The preset's LUT: user ./luts, then bundled, then its fallback; None if none installed."""
    if preset.lut is None:
        return None
    bundled = luts_dir or _DEFAULT_LUTS_DIR
    lut = get_lut(preset.lut.file, bundled)
    if lut is None and preset.lut.fallback:
        lut = get_lut(preset.lut.fallback, bundled)
    if lut is None and preset.lut.file not in _MISSING_LOGGED:
        _MISSING_LOGGED.add(preset.lut.file)
        level = log.info if preset.lut.optional else log.warning
        level("LUT %s for preset %s not installed; using its procedural look only", preset.lut.file, preset.id)
    return lut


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
        lut = preset_lut(preset, lut_base)
        if lut is not None and preset.lut is not None:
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
            if preset.dust_scratches > 0.02:
                work = apply_dust_and_scratches(work, preset.dust_scratches * s, rng=rng)
            # Grain goes last so nothing after it smooths, sharpens or recolours it
            if preset.grain.amount > 0.01:
                work = apply_seeded_grain(
                    work,
                    amount=preset.grain.amount * s,
                    grain_size=preset.grain.size,
                    mono=True,
                    rng=rng,
                )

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


_PREVIEW_POINT_CACHE: dict[tuple[str, int], list[int] | tuple[float, ...]] = {}


def _build_preview_lut768(
    preset: PresetDefinition,
    strength: float,
    luts_dir: Path,
) -> list[int]:
    """Extract fast 1D per-channel curve from 3D LUT + tone/color for full 640x480 live preview."""
    s = max(0.0, min(1.0, float(strength)))
    lut_arr: np.ndarray | None = None
    lut_s = s
    lut_obj = preset_lut(preset, luts_dir)
    if lut_obj is not None and preset.lut is not None:
        lut_arr = lut_obj.table_np  # [b, g, r, 3]
        lut_s = preset.lut.strength * s

    # Sample neutral ramp + subtle per-channel response from 3D LUT if present
    sz = lut_arr.shape[0] if lut_arr is not None else 0
    fade = preset.tone.fade * s
    contrast = preset.tone.contrast * s
    temp = preset.color.temperature * s
    sh_t = preset.color.shadow_tint
    hi_t = preset.color.highlight_tint
    floor = fade * 255.0

    tbl: list[int] = []
    for ch in range(3):
        ch_temp = 1.0 + 0.35 * temp if ch == 0 else (1.0 - 0.35 * temp if ch == 2 else 1.0)
        sh_off = sh_t[ch] * s
        hi_off = hi_t[ch] * s
        for i in range(256):
            x = i / 255.0
            if lut_arr is not None:
                # Blend neutral diagonal response (70%) + channel-biased LUT slice (30%)
                pos = x * (sz - 1)
                i0 = min(sz - 2, max(0, int(pos)))
                f = pos - i0
                diag = float(lut_arr[i0, i0, i0, ch] * (1.0 - f) + lut_arr[i0 + 1, i0 + 1, i0 + 1, ch] * f)
                v_x = x * (1.0 - lut_s) + diag * lut_s
            else:
                v_x = x

            if abs(contrast) > 1e-4:
                import math
                v_x = v_x - contrast * 0.22 * math.sin(2.0 * math.pi * v_x)

            v = floor + max(0.0, min(1.0, v_x)) * (255.0 - floor)
            v = v * ch_temp + sh_off * ((1.0 - x) ** 1.8) + hi_off * (x ** 1.8)
            tbl.append(max(0, min(255, int(round(v)))))
    return tbl


def apply_preview_preset(
    frame_rgb: np.ndarray,
    preset: PresetDefinition,
    strength: float,
    *,
    luts_dir: Path | None = None,
) -> np.ndarray:
    """Full-res 640x480 C-accelerated live-view preset preview (zero pixelation, >=24fps)."""
    if preset.id == "none" or strength <= 0.01:
        return frame_rgb
    s = max(0.0, min(1.0, float(strength)))
    sq = int(round(s * 20))
    if sq <= 0:
        return frame_rgb
    eff_s = sq / 20.0

    im = Image.fromarray(frame_rgb)
    lut_dir = luts_dir or _DEFAULT_LUTS_DIR
    key = (preset.id, sq)

    # Procedural saturation/contrast presets (Digicam 2003, Disposable Flash, Y2K Compact)
    if preset.lut is None and not preset.grain.mono:
        mat = _PREVIEW_POINT_CACHE.get(key)
        if not isinstance(mat, tuple):
            sat = max(0.0, 1.0 + (preset.color.saturation - 1.0) * eff_s)
            con = max(0.4, 1.0 + preset.tone.contrast * eff_s * 0.85)
            lift = preset.tone.fade * 255.0 * eff_s
            temp = preset.color.temperature * eff_s
            off_r = 128.0 * (1.0 - con) + lift + temp * 18.0
            off_g = 128.0 * (1.0 - con) + lift
            off_b = 128.0 * (1.0 - con) + lift - temp * 18.0
            sr, sg, sb = (1.0 - sat) * 0.299, (1.0 - sat) * 0.587, (1.0 - sat) * 0.114
            mat = (
                con * (sr + sat), con * sg, con * sb, off_r,
                con * sr, con * (sg + sat), con * sb, off_g,
                con * sr, con * sg, con * (sb + sat), off_b,
            )
            if len(_PREVIEW_POINT_CACHE) > 96:
                _PREVIEW_POINT_CACHE.clear()
            _PREVIEW_POINT_CACHE[key] = mat
        return np.asarray(im.convert("RGB", mat), dtype=np.uint8)

    if preset.lut is not None and preset.lut.file.startswith("builtin:"):
        lut_obj = preset_lut(preset, lut_dir)
        if lut_obj is not None:
            return np.asarray(apply_lut_pillow(im, lut_obj, strength=preset.lut.strength * eff_s), dtype=np.uint8)

    lut768 = _PREVIEW_POINT_CACHE.get(key)
    if not isinstance(lut768, list):
        lut768 = _build_preview_lut768(preset, eff_s, lut_dir)
        if len(_PREVIEW_POINT_CACHE) > 96:
            _PREVIEW_POINT_CACHE.clear()
        _PREVIEW_POINT_CACHE[key] = lut768

    if preset.grain.mono:
        gray = im.convert("L").point(lut768[256:512])
        return np.asarray(gray.convert("RGB"), dtype=np.uint8)

    return np.asarray(im.point(lut768), dtype=np.uint8)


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
    fill: bool = False,
    frames: bool = True,
    pad_rgb: tuple[int, int, int] = (26, 26, 28),
) -> Image.Image:
    """Render a visual thumbnail for the preset picker from the reference photo.

    ``fill=True`` centre-crops the reference to the thumbnail's aspect ratio first, so
    the result covers the whole box (no letterbox bars); ``frames=False`` shows only the
    colour/grain look without the instant/film border.
    """
    work = ref_img.copy()
    if fill:
        tw, th = thumb_size
        sw, sh = work.size
        target = tw / float(th)
        if sw / float(sh) > target:
            cw = int(round(sh * target))
            work = work.crop(((sw - cw) // 2, 0, (sw - cw) // 2 + cw, sh))
        else:
            ch = int(round(sw / target))
            work = work.crop((0, (sh - ch) // 2, sw, (sh - ch) // 2 + ch))
        # Render at 2.5x then downsample so grain/dust read at a realistic scale
        work = work.resize((int(tw * 2.5), int(th * 2.5)), Image.Resampling.BILINEAR)
    else:
        work.thumbnail((140, 105), Image.Resampling.BILINEAR)
    out = apply_preset_pipeline(
        work,
        preset,
        strength=1.0,
        captured_dt=datetime(2026, 12, 15, 16, 0, 0),
        date_stamp=False,
        seed=42,
        frames_enabled=frames,
        artifacts_enabled=True,
        luts_dir=luts_dir,
    )
    if fill and out.size != thumb_size and not frames:
        return out.convert("RGB").resize(thumb_size, Image.Resampling.LANCZOS)
    out.thumbnail(thumb_size, Image.Resampling.BILINEAR)
    # Pad/letterbox cleanly to exact thumbnail box on a neutral backing
    canvas = Image.new("RGB", thumb_size, pad_rgb)
    canvas.paste(out, ((thumb_size[0] - out.size[0]) // 2, (thumb_size[1] - out.size[1]) // 2))
    return canvas
