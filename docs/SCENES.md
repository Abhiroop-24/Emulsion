# RetroCam Scene Modes (`config/scenes.yaml`)

All scenes are defined declaratively in `config/scenes.yaml` and clamped at runtime against the OV5647's hardware `camera_controls` bounds.

## Hardware Measurements on OV5647 (Indoor Benchmark, M3)

| Scene | Mode / Metering / AWB | Key Control Overrides | Post-Process Hint | Measured FPS | Exp (us) | Gain | ColourGains (R, B) |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| `auto` | Normal / CentreWeighted / Auto | `FrameDurationLimits: [21581, 33333]` (keeps live >=30fps) | `mild_sharpen: true` | 33.3 | 29,989 | 3.38x | (1.42, 1.46) |
| `portrait` | Normal / CentreWeighted / Auto | `EV +0.3`, `Contrast 0.92`, `Saturation 0.95`, `Sharpness 0.75` | `shadow_lift: 0.05` | 32.4 | 30,834 | 4.00x | (1.40, 1.43) |
| `landscape` | Normal / Matrix / Daylight | `EV -0.2`, `Contrast 1.18`, `Saturation 1.15`, `Sharpness 1.35` | `mild_sharpen: true` | 33.3 | 29,989 | 3.00x | (1.41, 1.45) |
| `night` | Long / Matrix / Auto | `NoiseReductionMode 1` (HQ), `FrameDurationLimits: [33333, 500000]` | `shadow_lift: 0.08` | 29.9 | 29,989 | 3.31x | (1.42, 1.45) |
| `sports` | Short / CentreWeighted / Auto | `FrameDurationLimits: [21581, 33333]`, `Contrast 1.1`, `Sharpness 1.2` | `mild_sharpen: true` | 46.5 | 19,956 | 5.00x | (1.42, 1.45) |
| `backlight` | Normal / Spot / Auto | `EV +0.7`, `Contrast 0.9` | `shadow_lift: 0.12` | 29.9 | 33,239 | 4.62x | (1.41, 1.44) |
| `indoor` | Normal / CentreWeighted / Incandescent | `AeFlickerMode 1`, `AeFlickerPeriod 10000` (50Hz mains) | `shadow_lift: 0.04` | 33.3 | 29,989 | 3.88x | (1.13, 1.88) |

Note: Under bright outdoor light, `sports` and `auto` drop exposure down toward `1/1000s - 1/4000s` (OV5647 min `86 us`), while `night` permits up to `0.5 s` in dim scenes.
