"""Background still image processing worker (never blocks UI thread)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import ctypes
import gc
import hashlib
import io
import logging
from pathlib import Path
import queue
import threading
import time
from typing import Any, Callable
import numpy as np
from PIL import Image, ExifTags
from PIL.TiffImagePlugin import IFDRational

from retrocam.calibration import apply_flatfield
from retrocam.camera.controls import analogue_gain_to_iso
from retrocam.pipeline.clean import clean_still, downscale_area
from retrocam.config.schema import CalibrationSettings, CameraSettings, RetroCamConfig
from retrocam.storage import (
    PhotoPaths,
    StorageDB,
    atomic_move_file,
    atomic_save_jpeg,
    atomic_write_bytes,
    build_sidecar_payload,
    write_sidecar,
)

log = logging.getLogger("retrocam.pipeline.processor")

LookHook = Callable[[Image.Image, str, float, datetime, bool], Image.Image]


# Output megapixels per image-size setting; "2mp" follows camera.still.clean.target_megapixels
_TARGET_MP: dict[str, float] = {
    "5mp": 5.1,
    "vga": 0.31,
}


@dataclass
class CaptureJob:
    image_rgb: np.ndarray
    metadata: dict[str, Any]
    paths: PhotoPaths
    captured_dt: datetime
    clock_unsynced: bool
    look_id: str
    look_strength: float
    date_stamp: bool
    image_size: str
    scene_mode: str
    ev: float
    wb_label: str
    zoom: float
    mild_sharpen: bool
    save_original: bool
    jpeg_quality: int
    enqueue_upload: bool
    render_seed: int = 2026
    frames_enabled: bool = True
    artifacts_enabled: bool = True
    dng_temp_path: Path | None = None
    postprocess_hints: dict[str, Any] = field(default_factory=dict)


def build_exif_bytes(
    *,
    captured_dt: datetime,
    software: str,
    exposure_us: int,
    iso: int,
) -> bytes:
    """Build standard EXIF payload with Make, Model, Software, Orientation, and exposure tags."""
    exif = Image.Exif()
    dt_str = captured_dt.strftime("%Y:%m:%d %H:%M:%S")
    exif[ExifTags.Base.Make] = "Raspberry Pi"
    exif[ExifTags.Base.Model] = "OV5647 5MP"
    exif[ExifTags.Base.Orientation] = 1
    exif[ExifTags.Base.Software] = software
    exif[ExifTags.Base.DateTime] = dt_str
    exif_ifd = exif.get_ifd(0x8769)
    exif_ifd[ExifTags.Base.DateTimeOriginal] = dt_str
    if exposure_us > 0:
        exif_ifd[ExifTags.Base.ExposureTime] = IFDRational(int(exposure_us), 1_000_000)
    if iso > 0:
        exif_ifd[ExifTags.Base.ISOSpeedRatings] = int(iso)
    return exif.tobytes()


def _round_or_none(val: Any, nd: int) -> float | None:
    try:
        return round(float(val), nd)
    except (TypeError, ValueError):
        return None


class ProcessingWorker:
    """Sequential background worker executing the full still pipeline without blocking UI."""

    def __init__(
        self,
        cfg: RetroCamConfig,
        db: StorageDB,
        look_hook: LookHook | None = None,
    ) -> None:
        self._cfg = cfg
        self._db = db
        self._look_hook = look_hook
        self._queue: queue.Queue[CaptureJob | None] = queue.Queue(maxsize=6)
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._active_jobs = 0
        self.last_saved_path: Path | None = None
        self.last_thumb_path: Path | None = None
        self.last_error: str | None = None
        self.last_process_sec: float = 0.0
        self.total_saved: int = 0

    def set_look_hook(self, hook: LookHook) -> None:
        self._look_hook = hook

    def start(self) -> None:
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run, name="processing-worker", daemon=True)
        self._thread.start()

    def submit(self, job: CaptureJob) -> bool:
        try:
            with self._state_lock:
                self._active_jobs += 1
            self._queue.put(job, timeout=0.5)
            return True
        except queue.Full:
            with self._state_lock:
                self._active_jobs = max(0, self._active_jobs - 1)
            self.last_error = "Processing queue full; wait a moment"
            return False

    @property
    def pending_count(self) -> int:
        with self._state_lock:
            return self._active_jobs

    def wait_idle(self, timeout: float = 15.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.pending_count == 0:
                return True
            time.sleep(0.02)
        return self.pending_count == 0

    def _run(self) -> None:
        while not self._stop_ev.is_set():
            try:
                job = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if job is None:
                self._queue.task_done()
                break
            try:
                self._process_one(job)
            except Exception as exc:
                log.exception("Still processing failed for %s: %s", job.paths.stem, exc)
                self.last_error = f"Save failed: {exc}"
            finally:
                with self._state_lock:
                    self._active_jobs = max(0, self._active_jobs - 1)
                self._queue.task_done()

    def _process_one(self, job: CaptureJob) -> None:
        t0 = time.perf_counter()
        arr = job.image_rgb

        # 1. Optional raw DNG atomic move
        saved_dng_path: str | None = None
        if job.dng_temp_path is not None and job.dng_temp_path.exists():
            atomic_move_file(job.dng_temp_path, job.paths.dng_path)
            saved_dng_path = str(job.paths.dng_path)

        # 2. Unfiltered capture: the ISP output exactly as the camera produced it
        clean_cfg = self._cfg.camera.still.clean
        saved_unfiltered: str | None = None
        if job.save_original and job.paths.unfiltered_path is not None:
            atomic_save_jpeg(Image.fromarray(arr), job.paths.unfiltered_path, quality=95)
            saved_unfiltered = str(job.paths.unfiltered_path)

        # 3. Area downscale (averages sensor noise), then flat-field on the smaller image
        target_mp = _TARGET_MP.get(job.image_size, clean_cfg.target_megapixels)
        img = downscale_area(Image.fromarray(arr), target_mp)
        del arr
        job.image_rgb = np.empty((0,), dtype=np.uint8)
        if self._cfg.calibration.enabled:
            img = Image.fromarray(apply_flatfield(np.asarray(img), self._cfg.calibration))

        # 4. Clean: chroma denoise -> light luma denoise -> thresholded luma sharpen -> roll-off
        t_clean = time.perf_counter()
        if clean_cfg.enabled:
            sharpen = clean_cfg.sharpen_percent if job.mild_sharpen else 0
            run_cfg = replace(clean_cfg, sharpen_percent=sharpen)
            ev_comp = -float(job.metadata.get("RetroCamEvBias", 0.0))
            img = clean_still(img, run_cfg, ev_comp=ev_comp)
        clean_sec = time.perf_counter() - t_clean

        # Cleaned original (no Look) next to the final image
        saved_orig_path: str | None = None
        if job.save_original and job.look_id != "none":
            atomic_save_jpeg(img, job.paths.orig_path, quality=job.jpeg_quality)
            saved_orig_path = str(job.paths.orig_path)

        thumb_seed = img

        # 5. Preset / LUT / seeded artifacts / procedural frame / stamp
        jpeg_quality = job.jpeg_quality
        preset = self._cfg.presets.presets.get(job.look_id)
        if preset is not None and preset.jpeg_quality_override is not None:
            jpeg_quality = int(preset.jpeg_quality_override)

        if self._look_hook is not None:
            try:
                img = self._look_hook(
                    img,
                    job.look_id,
                    job.look_strength,
                    job.captured_dt,
                    job.date_stamp,
                    seed=job.render_seed,
                    frames_enabled=job.frames_enabled,
                    artifacts_enabled=job.artifacts_enabled,
                    polaroid_frame=job.frames_enabled,
                    catalogue=self._cfg.presets,
                )
            except TypeError:
                img = self._look_hook(
                    img,
                    job.look_id,
                    job.look_strength,
                    job.captured_dt,
                    job.date_stamp,
                )

        # 7. EXIF + in-memory JPEG encode + atomic write (avoids extra disk read for sha256)
        exp_us = int(job.metadata.get("ExposureTime", 0))
        gain = float(job.metadata.get("AnalogueGain", 1.0))
        iso = analogue_gain_to_iso(gain, self._cfg.camera.iso_gain_map)
        exif_bytes = build_exif_bytes(
            captured_dt=job.captured_dt,
            software=f"RetroCam {self._cfg.app.version}",
            exposure_us=exp_us,
            iso=iso,
        )
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=jpeg_quality, optimize=False, exif=exif_bytes)
        jpg_bytes = buf.getvalue()
        atomic_write_bytes(job.paths.jpeg_path, jpg_bytes)

        # 8. Thumbnail (160x120) — if a look altered aspect/frame (e.g. Polaroid 1:1), thumbnail from final img
        if job.look_id != "none" or job.date_stamp:
            tw = 160
            th = max(80, int(round(160 * img.size[1] / max(1, img.size[0]))))
            thumb = img.resize((tw, th), Image.Resampling.BILINEAR)
        else:
            thumb = thumb_seed.copy()
            thumb.thumbnail((160, 120), Image.Resampling.BILINEAR)
        atomic_save_jpeg(thumb, job.paths.thumb_path, quality=84)

        sha256 = hashlib.sha256(jpg_bytes).hexdigest()
        size_bytes = len(jpg_bytes)
        final_w, final_h = img.size

        # 9. Sidecar JSON
        sidecar = build_sidecar_payload(
            filename=job.paths.jpeg_path.name,
            rel_path=job.paths.rel_path,
            captured_at_iso=job.captured_dt.isoformat(),
            clock_unsynced=job.clock_unsynced,
            camera_meta={
                "model": "ov5647",
                "exposure_us": exp_us,
                "iso": iso,
                "analogue_gain": round(gain, 3),
                "digital_gain": _round_or_none(job.metadata.get("DigitalGain"), 4),
                "colour_gains": [round(float(g), 4) for g in job.metadata.get("ColourGains", ())],
                "colour_temp_k": job.metadata.get("ColourTemperature"),
                "lux": _round_or_none(job.metadata.get("Lux"), 1),
                "sensor_temp_c": _round_or_none(job.metadata.get("SensorTemperature"), 1),
                "still_controls": job.metadata.get("RetroCamStillControls", {}),
                "ev_bias": job.metadata.get("RetroCamEvBias", 0.0),
                "settle_frames": job.metadata.get("RetroCamSettleFrames"),
                "preview_exposure": job.metadata.get("RetroCamPreviewExposure"),
                "flash": job.metadata.get("RetroCamFlash"),
            },
            settings_used={
                "scene_mode": job.scene_mode,
                "look": job.look_id,
                "look_strength": job.look_strength,
                "preset_seed": job.render_seed,
                "frames_enabled": job.frames_enabled,
                "artifacts_enabled": job.artifacts_enabled,
                "jpeg_quality": jpeg_quality,
                "date_stamp": job.date_stamp,
                "image_size": job.image_size,
                "ev": job.ev,
                "wb": job.wb_label,
                "zoom": job.zoom,
                "mild_sharpen": job.mild_sharpen,
                "calibrated": self._cfg.calibration.enabled,
                "clean": clean_cfg.as_dict() if clean_cfg.enabled else None,
                "clean_sec": round(clean_sec, 3),
            },
            files_info={
                "jpeg": str(job.paths.jpeg_path),
                "dng": saved_dng_path,
                "original": saved_orig_path,
                "unfiltered": saved_unfiltered,
                "thumbnail": str(job.paths.thumb_path),
                "width": final_w,
                "height": final_h,
                "size_bytes": size_bytes,
                "sha256": sha256,
            },
            sync_info={
                "status": "pending" if job.enqueue_upload else "local",
                "remote_folder": self._cfg.sync.remote_folder,
            },
        )
        write_sidecar(job.paths.sidecar_path, sidecar)

        # 10. SQLite WAL index + optional upload enqueue
        self._db.insert_photo(
            filename=job.paths.jpeg_path.name,
            rel_path=job.paths.rel_path,
            abs_path=str(job.paths.jpeg_path),
            thumb_path=str(job.paths.thumb_path),
            dng_path=saved_dng_path,
            orig_path=saved_orig_path,
            sidecar_path=str(job.paths.sidecar_path),
            captured_at=job.captured_dt.isoformat(),
            clock_unsynced=job.clock_unsynced,
            width=final_w,
            height=final_h,
            size_bytes=size_bytes,
            sha256=sha256,
            look_id=job.look_id,
            look_strength=job.look_strength,
            scene_mode=job.scene_mode,
            iso=iso,
            shutter_us=exp_us,
            ev=job.ev,
            wb_label=job.wb_label,
            zoom=job.zoom,
            enqueue_upload=job.enqueue_upload,
            render_seed=job.render_seed,
        )

        self.last_saved_path = job.paths.jpeg_path
        self.last_thumb_path = job.paths.thumb_path
        self.last_error = None
        self.last_process_sec = time.perf_counter() - t0
        self.total_saved += 1
        del img, jpg_bytes, thumb, thumb_seed
        gc.collect()
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass
        log.info(
            "Saved photo %s (%dx%d, %.2f KB) in %.3fs",
            job.paths.jpeg_path.name,
            final_w,
            final_h,
            size_bytes / 1024.0,
            self.last_process_sec,
        )

    def stop(self) -> None:
        self._stop_ev.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5.0)
