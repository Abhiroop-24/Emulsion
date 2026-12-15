"""Hardware-bounded camera control mapping, ISO/shutter/WB helpers, and ScalerCrop math."""

from __future__ import annotations

from typing import Any
from retrocam.camera.interfaces import ControlBounds
from retrocam.config.schema import CameraSettings, IsoGainEntry


def clamp_scalar(value: float | int, bounds: ControlBounds | None) -> float | int:
    if bounds is None:
        return value
    lo, hi = bounds.minimum, bounds.maximum
    if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
        return max(lo, min(hi, value))
    return value


def clamp_controls(
    requested: dict[str, Any],
    bounds_map: dict[str, ControlBounds],
) -> dict[str, Any]:
    """Clamp requested libcamera controls strictly to hardware-reported bounds."""
    out: dict[str, Any] = {}
    for key, val in requested.items():
        if key not in bounds_map:
            continue
        b = bounds_map[key]
        if key == "FrameDurationLimits" and isinstance(val, (tuple, list)) and len(val) == 2:
            lo_b, hi_b = b.minimum, b.maximum
            min_fd = max(int(lo_b), min(int(hi_b), int(val[0])))
            max_fd = max(min_fd, min(int(hi_b), int(val[1])))
            out[key] = (min_fd, max_fd)
        elif key == "ColourGains" and isinstance(val, (tuple, list)) and len(val) == 2:
            lo_g, hi_g = float(b.minimum), float(b.maximum)
            out[key] = (
                max(lo_g, min(hi_g, float(val[0]))),
                max(lo_g, min(hi_g, float(val[1]))),
            )
        elif key == "ScalerCrop" and isinstance(val, (tuple, list)) and len(val) == 4:
            min_rect = b.minimum
            max_rect = b.maximum
            x, y, w, h = (int(v) for v in val)
            mw = max(int(min_rect[2]), min(int(max_rect[2]), w))
            mh = max(int(min_rect[3]), min(int(max_rect[3]), h))
            mx = max(int(max_rect[0]), min(int(max_rect[0]) + int(max_rect[2]) - mw, x))
            my = max(int(max_rect[1]), min(int(max_rect[1]) + int(max_rect[3]) - mh, y))
            out[key] = (mx, my, mw, mh)
        elif isinstance(val, bool):
            out[key] = val
        elif isinstance(val, int) and isinstance(b.minimum, int):
            out[key] = int(clamp_scalar(val, b))
        elif isinstance(val, (int, float)) and isinstance(b.minimum, (int, float)):
            out[key] = float(clamp_scalar(float(val), b))
        else:
            out[key] = val
    return out


def iso_to_analogue_gain(
    iso: int,
    iso_map: tuple[IsoGainEntry, ...],
    gain_bounds: ControlBounds | None = None,
) -> float:
    """Map ISO value to hardware AnalogueGain using configured table + hardware bounds."""
    if not iso_map:
        gain = max(1.0, iso / 100.0)
    else:
        sorted_map = sorted(iso_map, key=lambda e: e.iso)
        if iso <= sorted_map[0].iso:
            gain = sorted_map[0].gain
        elif iso >= sorted_map[-1].iso:
            gain = sorted_map[-1].gain
        else:
            gain = sorted_map[0].gain
            for a, b in zip(sorted_map, sorted_map[1:]):
                if a.iso <= iso <= b.iso:
                    t = (iso - a.iso) / max(1, b.iso - a.iso)
                    gain = a.gain + t * (b.gain - a.gain)
                    break
    return float(clamp_scalar(gain, gain_bounds))


def analogue_gain_to_iso(gain: float, iso_map: tuple[IsoGainEntry, ...]) -> int:
    """Invert AnalogueGain to nearest display ISO."""
    if not iso_map:
        return max(100, int(round(gain * 100)))
    closest = min(iso_map, key=lambda e: abs(e.gain - gain))
    if abs(closest.gain - gain) < 0.15:
        return closest.iso
    return max(50, int(round(gain * 100)))


def kelvin_to_colour_gains(kelvin: int) -> tuple[float, float]:
    """Convert color temperature (2500K-9000K) to OV5647-calibrated (R_gain, B_gain).

    Anchored to observed M0 AWB readout: 4675K -> (1.496, 1.395) under ov5647.json.
    """
    k = max(2500, min(9000, int(kelvin)))
    # Smooth anchor interpolation around 4675K
    if k <= 4675:
        t = (k - 2500) / (4675 - 2500)
        r_gain = 1.02 + t * (1.496 - 1.02)
        b_gain = 2.25 + t * (1.395 - 2.25)
    else:
        t = (k - 4675) / (9000 - 4675)
        r_gain = 1.496 + t * (2.28 - 1.496)
        b_gain = 1.395 + t * (1.06 - 1.395)
    return (round(r_gain, 3), round(b_gain, 3))


def compute_scaler_crop(
    zoom: float,
    bounds: ControlBounds | None = None,
    sensor_full_rect: tuple[int, int, int, int] = (0, 0, 2592, 1944),
) -> tuple[int, int, int, int]:
    """Compute centered even-aligned ScalerCrop rect for 1x/2x/4x digital zoom."""
    if bounds is not None and isinstance(bounds.maximum, (tuple, list)) and len(bounds.maximum) == 4:
        full_x, full_y, full_w, full_h = (int(v) for v in bounds.maximum)
        min_w = int(bounds.minimum[2]) if isinstance(bounds.minimum, (tuple, list)) else 128
        min_h = int(bounds.minimum[3]) if isinstance(bounds.minimum, (tuple, list)) else 128
    else:
        full_x, full_y, full_w, full_h = sensor_full_rect
        min_w, min_h = 128, 128

    z = max(1.0, float(zoom))
    cw = max(min_w, int(round(full_w / z))) & ~1
    ch = max(min_h, int(round(full_h / z))) & ~1
    cx = (full_x + (full_w - cw) // 2) & ~1
    cy = (full_y + (full_h - ch) // 2) & ~1
    return (cx, cy, cw, ch)


def format_shutter_us(us: int | None) -> str:
    if not us or us <= 0:
        return "--"
    if us >= 1_000_000:
        return f"{us / 1_000_000:.1f}s"
    if us >= 250_000:
        return f"{us / 1_000_000:.2f}s"
    denom = max(1, int(round(1_000_000 / us)))
    return f"1/{denom}"


def build_manual_controls(
    cam_cfg: CameraSettings,
    bounds_map: dict[str, ControlBounds],
    *,
    iso: int,
    shutter_us: int,
    ev: float,
    wb_preset: str,
    wb_kelvin: int | None,
    metering_mode: int,
    zoom: float,
    mild_sharpen: bool,
) -> dict[str, Any]:
    """Build hardware-clamped control dictionary for Manual exposure mode."""
    gain = iso_to_analogue_gain(iso, cam_cfg.iso_gain_map, bounds_map.get("AnalogueGain"))
    raw: dict[str, Any] = {
        "AeEnable": False,
        "ExposureTime": int(shutter_us),
        "AnalogueGain": float(gain),
        "ExposureValue": float(ev),
        "AeMeteringMode": int(metering_mode),
        "Sharpness": 1.25 if mild_sharpen else 0.9,
        "ScalerCrop": compute_scaler_crop(zoom, bounds_map.get("ScalerCrop")),
    }
    if wb_kelvin is not None:
        raw["AwbEnable"] = False
        raw["ColourGains"] = kelvin_to_colour_gains(wb_kelvin)
    else:
        preset = cam_cfg.wb_presets.get(wb_preset, cam_cfg.wb_presets["auto"])
        raw["AwbEnable"] = preset.awb_enable
        if preset.awb_enable:
            raw["AwbMode"] = preset.awb_mode
        elif preset.colour_gains is not None:
            raw["ColourGains"] = preset.colour_gains
    return clamp_controls(raw, bounds_map)
