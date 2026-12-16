"""Camera backend interfaces and typed data structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
import numpy as np


@dataclass(frozen=True)
class ControlBounds:
    minimum: Any
    maximum: Any
    default: Any = None


@dataclass(frozen=True)
class CameraCapabilities:
    model: str
    sensor_modes: tuple[dict[str, Any], ...]
    controls: dict[str, ControlBounds]
    tuning_file: str


@dataclass(frozen=True)
class FramePacket:
    frame_rgb: np.ndarray
    metadata: dict[str, Any]
    timestamp_ns: int
    frame_id: int


@dataclass(frozen=True)
class StillCaptureResult:
    image_rgb: np.ndarray
    metadata: dict[str, Any]
    captured_at_ns: int
    dng_temp_path: Path | None = None


@dataclass
class CameraStatus:
    connected: bool = False
    streaming: bool = False
    error_message: str | None = None
    last_frame_id: int = 0
    measured_fps: float = 0.0
    controls_applied: dict[str, Any] = field(default_factory=dict)


class CameraBackend(Protocol):
    """Abstract camera hardware interface."""

    capabilities: CameraCapabilities
    status: CameraStatus

    def start(self) -> None:
        ...

    def stop(self) -> None:
        ...

    def get_latest_frame(self) -> FramePacket | None:
        ...

    def set_controls(self, controls: dict[str, Any]) -> dict[str, Any]:
        ...

    def set_rotation(self, rotation_deg: int) -> None:
        ...

    def capture_still(
        self,
        save_dng: bool = False,
        dng_temp_path: Path | None = None,
        exposure_meta: dict[str, Any] | None = None,
    ) -> StillCaptureResult:
        """exposure_meta: meter the still from this preview metadata instead of the newest frame
        (flash Fill mode uses the exposure from before the light came on)."""
        ...
