from pathlib import Path

from retrocam.camera import (
    FakeCameraBackend,
    build_manual_controls,
    build_scene_controls,
    clamp_controls,
    compute_scaler_crop,
    format_shutter_us,
    iso_to_analogue_gain,
)
from retrocam.config import load_config


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_controls_clamped_to_hardware_bounds() -> None:
    cfg = load_config(REPO_ROOT / "config")
    cam = FakeCameraBackend()
    cam.start()
    clamped = clamp_controls(
        {
            "ExposureTime": 10,         # below min 86
            "AnalogueGain": 999.0,      # above max 63.9375
            "ExposureValue": -20.0,     # below min -8.0
            "ScalerCrop": (0, 0, 10, 10),
        },
        cam.capabilities.controls,
    )
    assert clamped["ExposureTime"] == 86
    assert clamped["AnalogueGain"] == 63.9375
    assert clamped["ExposureValue"] == -8.0
    assert clamped["ScalerCrop"] == (0, 0, 128, 128)
    assert iso_to_analogue_gain(3200, cfg.camera.iso_gain_map, cam.capabilities.controls["AnalogueGain"]) == 32.0


def test_scaler_crop_zoom_levels() -> None:
    cam = FakeCameraBackend()
    bounds = cam.capabilities.controls["ScalerCrop"]
    assert compute_scaler_crop(1.0, bounds) == (0, 0, 2592, 1944)
    assert compute_scaler_crop(2.0, bounds) == (648, 486, 1296, 972)
    x4, y4, w4, h4 = compute_scaler_crop(4.0, bounds)
    assert w4 == 648 and h4 == 486
    assert x4 % 2 == 0 and y4 % 2 == 0


def test_scene_and_manual_control_bundles() -> None:
    cfg = load_config(REPO_ROOT / "config")
    cam = FakeCameraBackend()
    for scene_key, scene_def in cfg.scenes.items():
        ctrls = build_scene_controls(scene_def, cfg.camera, cam.capabilities.controls, zoom=2.0)
        assert ctrls["ScalerCrop"] == (648, 486, 1296, 972)
    man = build_manual_controls(
        cfg.camera,
        cam.capabilities.controls,
        iso=400,
        shutter_us=16667,
        ev=0.0,
        wb_preset="auto",
        wb_kelvin=5500,
        metering_mode=0,
        zoom=1.0,
        mild_sharpen=True,
    )
    assert man["AeEnable"] is False
    assert man["AwbEnable"] is False
    assert man["ExposureTime"] == 16667
    assert man["AnalogueGain"] == 4.0
    assert format_shutter_us(16667) == "1/60"
    assert format_shutter_us(500000) == "0.50s"


def test_fake_camera_missing_fails_gracefully() -> None:
    cam = FakeCameraBackend(fail_open=True)
    cam.start()
    assert not cam.status.connected
    assert cam.status.error_message is not None
    assert cam.get_latest_frame() is None
