"""Deterministic fake camera backend for tests and headless UI screenshots."""

from __future__ import annotations

import math
from pathlib import Path
import threading
import time
from typing import Any
import numpy as np

from retrocam.camera.controls import clamp_controls
from retrocam.camera.interfaces import (
    CameraCapabilities,
    CameraStatus,
    ControlBounds,
    FramePacket,
    StillCaptureResult,
)


def _ov5647_bounds() -> dict[str, ControlBounds]:
    return {
        "AeEnable": ControlBounds(False, True, True),
        "AwbEnable": ControlBounds(False, True, True),
        "ExposureTime": ControlBounds(86, 3066985, 20000),
        "AnalogueGain": ControlBounds(1.0, 63.9375, 1.0),
        "ExposureValue": ControlBounds(-8.0, 8.0, 0.0),
        "ColourGains": ControlBounds(0.0, 32.0, (1.5, 1.4)),
        "Contrast": ControlBounds(0.0, 32.0, 1.0),
        "Saturation": ControlBounds(0.0, 32.0, 1.0),
        "Sharpness": ControlBounds(0.0, 16.0, 1.0),
        "Brightness": ControlBounds(-1.0, 1.0, 0.0),
        "FrameDurationLimits": ControlBounds(21581, 3067365, (33333, 33333)),
        "ScalerCrop": ControlBounds((0, 0, 128, 128), (0, 0, 2592, 1944), (0, 0, 2592, 1944)),
        "AeMeteringMode": ControlBounds(0, 3, 0),
        "AeExposureMode": ControlBounds(0, 3, 0),
        "AwbMode": ControlBounds(0, 7, 0),
        "NoiseReductionMode": ControlBounds(0, 4, 2),
        "AeFlickerMode": ControlBounds(0, 1, 0),
        "AeFlickerPeriod": ControlBounds(100, 1000000, 10000),
    }


def make_fixture_scene(width: int, height: int, tick: int = 0) -> np.ndarray:
    """Render a deterministic colorful 4:3 outdoor-style test scene (sunset sky + hills + subject)."""
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    img = np.zeros((height, width, 3), dtype=np.float32)

    # Warm sky gradient transitioning to deep blue zenith
    sky_mask = y < 0.58
    t_sky = np.clip(y / 0.58, 0.0, 1.0)
    sky_r = 65.0 + 170.0 * (t_sky ** 1.4)
    sky_g = 115.0 + 95.0 * (t_sky ** 1.2)
    sky_b = 195.0 - 45.0 * (t_sky ** 1.3)

    # Hills + foreground
    ridge = 0.56 + 0.05 * np.sin(x * 7.0 + 0.6)
    hill_mask = y >= ridge
    ground_r = 46.0 + 55.0 * (1.0 - y)
    ground_g = 86.0 + 70.0 * np.sin(x * 3.1 + 0.5) * 0.4
    ground_b = 52.0 + 25.0 * y

    img[..., 0] = np.where(hill_mask, ground_r, sky_r)
    img[..., 1] = np.where(hill_mask, ground_g, sky_g)
    img[..., 2] = np.where(hill_mask, ground_b, sky_b)

    # Sun disc + subtle lens glow
    sx, sy = 0.72, 0.30
    d2 = (x - sx) ** 2 * ((width / height) ** 2) + (y - sy) ** 2
    glow = np.exp(-d2 / 0.025) * 90.0
    sun = (d2 < 0.0022).astype(np.float32) * 140.0
    img[..., 0] += glow * 1.1 + sun
    img[..., 1] += glow * 0.85 + sun * 0.95
    img[..., 2] += glow * 0.45 + sun * 0.75

    # Mid-ground architectural/geometric target block for crisp contrast & edges
    bx0, bx1 = int(width * 0.24), int(width * 0.44)
    by0, by1 = int(height * 0.45), int(height * 0.78)
    img[by0:by1, bx0:bx1] = np.array([185.0, 145.0, 108.0], dtype=np.float32)
    img[by0 + 12 : by0 + 36, bx0 + 12 : bx1 - 12] = np.array([40.0, 52.0, 68.0], dtype=np.float32)

    # Color checker swatches in lower-left for LUT / calibration inspection
    swatches = [
        (205, 62, 58),
        (58, 165, 92),
        (54, 108, 198),
        (225, 198, 65),
        (235, 235, 235),
        (36, 36, 36),
    ]
    sw_w = max(8, width // 22)
    sw_h = max(8, height // 16)
    for i, rgb in enumerate(swatches):
        sx0 = int(width * 0.06) + i * (sw_w + 3)
        sy0 = int(height * 0.83)
        img[sy0 : sy0 + sw_h, sx0 : sx0 + sw_w] = np.array(rgb, dtype=np.float32)

    # Subtle animated indicator pixel bar when tick > 0
    if tick > 0:
        px = int(((tick * 7) % max(1, width - 20)) + 10)
        py = int(height * 0.12)
        img[py : py + 6, px : px + 6] = 240.0

    return np.clip(img, 0, 255).astype(np.uint8)


class FakeCameraBackend:
    """In-memory deterministic camera backend for tests, headless mode, and failure injection."""

    def __init__(
        self,
        preview_size: tuple[int, int] = (640, 480),
        still_size: tuple[int, int] = (640, 480),
        fail_open: bool = False,
        fps: float = 30.0,
    ) -> None:
        self.preview_size = preview_size
        self.still_size = still_size
        self.fail_open = fail_open
        self.fps = fps
        self.capabilities = CameraCapabilities(
            model="fake-ov5647",
            sensor_modes=(
                {"size": (1296, 972), "fps": 46.34},
                {"size": (2592, 1944), "fps": 15.63},
            ),
            controls=_ov5647_bounds(),
            tuning_file="fake_ov5647.json",
        )
        self.status = CameraStatus(connected=False, streaming=False)
        self._frame_id = 0
        self._base_preview = make_fixture_scene(*preview_size, tick=0)
        self._base_still = (
            self._base_preview
            if still_size == preview_size
            else make_fixture_scene(*still_size, tick=0)
        )
        self._controls: dict[str, Any] = {
            "ExposureTime": 16667,
            "AnalogueGain": 1.0,
            "ColourGains": (1.5, 1.4),
            "ScalerCrop": (0, 0, 2592, 1944),
        }
        self._lock = threading.Lock()
        self._last_tick = time.monotonic()

    def start(self) -> None:
        if self.fail_open:
            self.status.connected = False
            self.status.streaming = False
            self.status.error_message = "Simulated missing camera"
            return
        self.status.connected = True
        self.status.streaming = True
        self.status.error_message = None
        self.status.measured_fps = self.fps

    def stop(self) -> None:
        self.status.streaming = False
        self.status.connected = False

    def get_latest_frame(self) -> FramePacket | None:
        if not self.status.connected:
            return None
        with self._lock:
            self._frame_id += 1
            frame = self._apply_zoom_preview(self._base_preview)
            meta = {
                "ExposureTime": int(self._controls.get("ExposureTime", 16667)),
                "AnalogueGain": float(self._controls.get("AnalogueGain", 1.0)),
                "DigitalGain": 1.0,
                "ColourGains": self._controls.get("ColourGains", (1.5, 1.4)),
                "ColourTemperature": 5200,
            }
            self.status.last_frame_id = self._frame_id
            return FramePacket(
                frame_rgb=frame,
                metadata=meta,
                timestamp_ns=time.monotonic_ns(),
                frame_id=self._frame_id,
            )

    def _apply_zoom_preview(self, src: np.ndarray) -> np.ndarray:
        crop = self._controls.get("ScalerCrop", (0, 0, 2592, 1944))
        cx, cy, cw, ch = (int(v) for v in crop)
        if cw >= 2590 and ch >= 1940:
            return src
        h, w, _ = src.shape
        x0 = max(0, min(w - 4, int(round(cx * w / 2592))))
        y0 = max(0, min(h - 4, int(round(cy * h / 1944))))
        rw = max(4, min(w - x0, int(round(cw * w / 2592))))
        rh = max(4, min(h - y0, int(round(ch * h / 1944))))
        sub = src[y0 : y0 + rh, x0 : x0 + rw]
        # Nearest/bilinear fast resize via index grid
        yy = np.linspace(0, rh - 1, h).astype(np.int32)[:, None]
        xx = np.linspace(0, rw - 1, w).astype(np.int32)[None, :]
        return sub[yy, xx]

    def set_controls(self, controls: dict[str, Any]) -> dict[str, Any]:
        clamped = clamp_controls(controls, self.capabilities.controls)
        with self._lock:
            self._controls.update(clamped)
            self.status.controls_applied = dict(self._controls)
        return clamped

    def set_rotation(self, rotation_deg: int) -> None:
        pass

    def capture_still(
        self,
        save_dng: bool = False,
        dng_temp_path: Path | None = None,
        exposure_meta: dict[str, Any] | None = None,
    ) -> StillCaptureResult:
        if not self.status.connected:
            raise RuntimeError(self.status.error_message or "Camera unavailable")
        img = self._apply_zoom_preview(self._base_still)
        saved_dng: Path | None = None
        if save_dng and dng_temp_path is not None:
            dng_temp_path.parent.mkdir(parents=True, exist_ok=True)
            dng_temp_path.write_bytes(b"II*\x00FAKE_DNG")
            saved_dng = dng_temp_path
        meta = {
            "ExposureTime": int(self._controls.get("ExposureTime", 16667)),
            "AnalogueGain": float(self._controls.get("AnalogueGain", 1.0)),
            "DigitalGain": 1.0,
            "ColourGains": self._controls.get("ColourGains", (1.5, 1.4)),
            "ColourTemperature": 5200,
        }
        return StillCaptureResult(
            image_rgb=img,
            metadata=meta,
            captured_at_ns=time.monotonic_ns(),
            dng_temp_path=saved_dng,
        )
