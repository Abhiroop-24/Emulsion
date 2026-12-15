"""Config-driven scene bundle resolution."""

from __future__ import annotations

from typing import Any
from retrocam.camera.controls import clamp_controls, compute_scaler_crop, kelvin_to_colour_gains
from retrocam.camera.interfaces import ControlBounds
from retrocam.config.schema import CameraSettings, SceneDefinition


def build_scene_controls(
    scene: SceneDefinition,
    cam_cfg: CameraSettings,
    bounds_map: dict[str, ControlBounds],
    *,
    ev_override: float | None = None,
    wb_preset: str = "auto",
    wb_kelvin: int | None = None,
    metering_override: int | None = None,
    zoom: float = 1.0,
    mild_sharpen: bool | None = None,
) -> dict[str, Any]:
    """Merge YAML scene controls with user overrides and clamp to sensor limits."""
    merged = dict(scene.controls)
    if ev_override is not None:
        merged["ExposureValue"] = float(ev_override)
    if metering_override is not None:
        merged["AeMeteringMode"] = int(metering_override)
    if mild_sharpen is not None:
        base_sharp = float(merged.get("Sharpness", 1.0))
        merged["Sharpness"] = max(base_sharp, 1.25) if mild_sharpen else min(base_sharp, 0.9)

    if wb_kelvin is not None:
        merged["AwbEnable"] = False
        merged["ColourGains"] = kelvin_to_colour_gains(wb_kelvin)
    elif wb_preset != "auto" and wb_preset in cam_cfg.wb_presets:
        preset = cam_cfg.wb_presets[wb_preset]
        merged["AwbEnable"] = preset.awb_enable
        if preset.awb_enable:
            merged["AwbMode"] = preset.awb_mode
        elif preset.colour_gains is not None:
            merged["ColourGains"] = preset.colour_gains

    merged["ScalerCrop"] = compute_scaler_crop(zoom, bounds_map.get("ScalerCrop"))
    return clamp_controls(merged, bounds_map)
