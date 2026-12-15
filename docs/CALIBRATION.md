# OV5647 Clone Camera Inspection & Calibration Workflow

## 1. Observed Hardware Findings (M0)

- **Detected Sensor**: `ov5647` (`2592x1944 10-bit GBRG`), tuning file `/usr/share/libcamera/ipa/rpi/vc4/ov5647.json` (version 2.0, `bcm2835` ISP).
- **IR-Cut Filter**: **Present.** Daylight/indoor colors render accurately (orange wall, neutral white ceiling, skin tones) without the global pink/magenta IR washout seen on NoIR modules.
- **Sensor Mounting Orientation**: Test shot `test_default.jpg` was inverted 180 degrees in current rig; mitigated in hardware via `Transform(hflip=True, vflip=True)` (`camera.rotation_deg: 180`).
- **Noise & Hot Pixels**:
  - Temporal pixel stddev across 5 consecutive preview frames (`AnalogueGain=4.00`, `ExposureTime=40173us`): **1.49 DN** (out of 255).
  - Raw 10-bit GBRG hot-pixel count (`> max(4 * median, 900)`): **0 / 1,259,712 green pixels (0.0000%)**.
- **Lens Shading / Vignetting**:
  - `ov5647.json` `rpi.alsc` specifies `luminance_strength: 0.5` over a `2.25x` corner-to-center `luminance_lut`, leaving intentional ~20-40% residual peripheral falloff plus slight corner hue cast (`R/G=0.928, B/G=1.067` at extreme bottom-left vs `R/G=0.945, B/G=1.053` center ceiling).

## 2. Calibration Workflow

1. **Default Profile (`config/calibration.yaml`)**: Applies mild, bounded radial flat-field compensation (`max_gain: 1.45`, `strength: 0.70`) and sparse isolated hot-pixel suppression (`threshold_ratio: 4.0`) in memory-safe 162-row strips (`apply_flatfield`).
2. **Custom Flat-Field Capture**: Point the camera at a uniformly lit matte white card/diffuser filling the frame, run:
   ```bash
   python3 -m retrocam.calibration.tools --capture-flatfield
   ```
   This computes a `12x16` smoothed per-channel gain grid normalized to the central 2x2 blocks, writes it to `config/calibration.yaml`, and generates a before/after verification PNG.
