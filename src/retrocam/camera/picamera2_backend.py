"""Picamera2/libcamera backend for OV5647 on Raspberry Pi 3B+."""

from __future__ import annotations

import logging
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
from retrocam.config.schema import CameraSettings

log = logging.getLogger("retrocam.camera.picamera2")


def _default_bounds() -> dict[str, ControlBounds]:
    # Fallback bounds matching observed OV5647 hardware controls before live query
    return {
        "ExposureTime": ControlBounds(86, 3066985, 20000),
        "AnalogueGain": ControlBounds(1.0, 63.9375, 1.0),
        "ExposureValue": ControlBounds(-8.0, 8.0, 0.0),
        "ColourGains": ControlBounds(0.0, 32.0, (1.4, 1.4)),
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


class Picamera2Backend:
    """Thread-safe non-blocking Picamera2 camera service."""

    def __init__(self, settings: CameraSettings) -> None:
        self._settings = settings
        self.status = CameraStatus(connected=False, streaming=False)
        self.capabilities = CameraCapabilities(
            model="ov5647",
            sensor_modes=(),
            controls=_default_bounds(),
            tuning_file=str(settings.tuning_file),
        )
        self._picam: Any = None
        self._preview_cfg: Any = None
        self._lock = threading.Lock()
        self._pause_stream = threading.Event()
        self._stream_idle = threading.Event()
        self._stream_idle.set()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest_frame: FramePacket | None = None
        self._frame_lock = threading.Lock()
        self._frame_id = 0
        self._rotation_deg = settings.rotation_deg
        self._pending_controls: dict[str, Any] = {}

    def _build_transform(self) -> Any:
        from libcamera import Transform  # type: ignore

        if self._rotation_deg == 180:
            return Transform(hflip=1, vflip=1)
        return Transform()

    def _build_preview_config(self) -> Any:
        p = self._settings.preview
        return self._picam.create_preview_configuration(
            main={"size": (p.width, p.height), "format": p.pixel_format},
            sensor={"output_size": (p.sensor_width, p.sensor_height)},
            buffer_count=p.buffer_count,
            transform=self._build_transform(),
        )

    def _build_still_config(self, save_dng: bool) -> Any:
        s = self._settings.still
        kwargs: dict[str, Any] = {
            "main": {"size": (s.width, s.height), "format": s.pixel_format},
            "buffer_count": s.buffer_count,
            "transform": self._build_transform(),
        }
        if save_dng:
            kwargs["raw"] = {"size": (s.width, s.height)}
        return self._picam.create_still_configuration(**kwargs)

    def start(self) -> None:
        self._stop_ev.clear()
        self._init_camera()
        self._thread = threading.Thread(target=self._run_loop, name="camera-service", daemon=True)
        self._thread.start()

    def _init_camera(self) -> bool:
        try:
            from picamera2 import Picamera2  # type: ignore

            tuning = None
            default_tuning = Path("/usr/share/libcamera/ipa/rpi/vc4/ov5647.json")
            if self._settings.tuning_file.exists() and self._settings.tuning_file != default_tuning:
                tuning = Picamera2.load_tuning_file(str(self._settings.tuning_file))

            cam = Picamera2(tuning=tuning) if tuning is not None else Picamera2()
            # Avoid invoking cam.sensor_modes at boot (probes 4 modes sequentially via configure()).
            modes: tuple[dict[str, Any], ...] = (
                {"size": (1296, 972), "fps": 46.34},
                {"size": (2592, 1944), "fps": 15.63},
            )
            preview_cfg = self._build_preview_config_for(cam)
            cam.configure(preview_cfg)

            ctrl_bounds: dict[str, ControlBounds] = {}
            for k, val in cam.camera_controls.items():
                if isinstance(val, tuple) and len(val) >= 2:
                    ctrl_bounds[k] = ControlBounds(val[0], val[1], val[2] if len(val) > 2 else None)

            self.capabilities = CameraCapabilities(
                model=str(cam.camera_properties.get("Model", "ov5647")),
                sensor_modes=modes,
                controls=ctrl_bounds or _default_bounds(),
                tuning_file=str(self._settings.tuning_file),
            )
            cam.start()
            with self._lock:
                self._picam = cam
                self._preview_cfg = preview_cfg
            if self._pending_controls:
                self.set_controls(self._pending_controls)
            self.status.connected = True
            self.status.streaming = True
            self.status.error_message = None
            log.info("Picamera2 started (%s)", self.capabilities.model)
            return True
        except Exception as exc:
            self.status.connected = False
            self.status.streaming = False
            self.status.error_message = f"Camera unavailable: {exc}"
            log.error("Picamera2 init failed: %s", exc)
            return False

    def _build_preview_config_for(self, cam: Any) -> Any:
        p = self._settings.preview
        return cam.create_preview_configuration(
            main={"size": (p.width, p.height), "format": p.pixel_format},
            sensor={"output_size": (p.sensor_width, p.sensor_height)},
            buffer_count=p.buffer_count,
            transform=self._build_transform(),
        )

    def _run_loop(self) -> None:
        fps_t0 = time.monotonic()
        fps_count = 0
        while not self._stop_ev.is_set():
            if self._pause_stream.is_set():
                self._stream_idle.set()
                time.sleep(0.01)
                continue
            with self._lock:
                cam = self._picam
                if cam is None:
                    self._stream_idle.set()
                    need_init = True
                else:
                    need_init = False
                    self._stream_idle.clear()
            if need_init:
                time.sleep(1.0)
                self._init_camera()
                continue
            try:
                req = cam.capture_request(flush=False)
                try:
                    arr = req.make_array("main")
                    meta = req.get_metadata()
                finally:
                    req.release()
                # Copy decoupled 3-channel RGB buffer so Picamera2 buffer pool returns immediately
                if arr.ndim == 3 and arr.shape[2] == 4:
                    arr = arr[..., :3]
                frame_copy = np.ascontiguousarray(arr)
                now_ns = time.monotonic_ns()
                with self._frame_lock:
                    self._frame_id += 1
                    self._latest_frame = FramePacket(
                        frame_rgb=frame_copy,
                        metadata=dict(meta),
                        timestamp_ns=now_ns,
                        frame_id=self._frame_id,
                    )
                    self.status.last_frame_id = self._frame_id
                self.status.streaming = True
                fps_count += 1
                elapsed = time.monotonic() - fps_t0
                if elapsed >= 1.0:
                    self.status.measured_fps = fps_count / elapsed
                    fps_count = 0
                    fps_t0 = time.monotonic()
            except Exception as exc:
                log.warning("Camera frame capture error: %s", exc)
                self.status.streaming = False
                self.status.error_message = f"Camera stream interrupted: {exc}"
                time.sleep(0.25)
            finally:
                self._stream_idle.set()

    def get_latest_frame(self) -> FramePacket | None:
        with self._frame_lock:
            return self._latest_frame

    def set_controls(self, controls: dict[str, Any]) -> dict[str, Any]:
        clamped = clamp_controls(controls, self.capabilities.controls)
        self._pending_controls = dict(clamped)
        with self._lock:
            if self._picam is not None and clamped:
                try:
                    self._picam.set_controls(clamped)
                    self.status.controls_applied = dict(clamped)
                except Exception as exc:
                    log.warning("Failed setting controls %s: %s", clamped, exc)
        return clamped

    def set_rotation(self, rotation_deg: int) -> None:
        if rotation_deg not in (0, 180) or rotation_deg == self._rotation_deg:
            return
        self._rotation_deg = rotation_deg
        with self._lock:
            if self._picam is not None:
                self._preview_cfg = self._build_preview_config_for(self._picam)
                self._picam.switch_mode(self._preview_cfg)
                if self._pending_controls:
                    self._picam.set_controls(self._pending_controls)

    def capture_still(self, save_dng: bool = False, dng_temp_path: Path | None = None) -> StillCaptureResult:
        self._pause_stream.set()
        self._stream_idle.wait(timeout=2.0)
        try:
            with self._lock:
                if self._picam is None:
                    raise RuntimeError(self.status.error_message or "Camera is not connected")
                still_cfg = self._build_still_config(save_dng=save_dng)
                req = self._picam.switch_mode_and_capture_request(still_cfg)
                try:
                    arr = np.ascontiguousarray(req.make_array("main"))
                    meta = dict(req.get_metadata())
                    saved_dng: Path | None = None
                    if save_dng and dng_temp_path is not None:
                        dng_temp_path.parent.mkdir(parents=True, exist_ok=True)
                        req.save_dng(str(dng_temp_path))
                        saved_dng = dng_temp_path
                finally:
                    req.release()
                    self._picam.switch_mode(self._preview_cfg)
                    if self._pending_controls:
                        self._picam.set_controls(self._pending_controls)
                return StillCaptureResult(
                    image_rgb=arr,
                    metadata=meta,
                    captured_at_ns=time.monotonic_ns(),
                    dng_temp_path=saved_dng,
                )
        finally:
            self._pause_stream.clear()

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        with self._lock:
            if self._picam is not None:
                try:
                    self._picam.stop()
                    self._picam.close()
                except Exception:
                    pass
                self._picam = None
        self.status.streaming = False
        self.status.connected = False
