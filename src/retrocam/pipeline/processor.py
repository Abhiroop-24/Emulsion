"""Background still processing worker (never blocks the UI thread).

Two stages per capture:
  1. quick: downscale + clean, then the cleaned JPEG, sidecar, thumbnail and
     database row are written at once, so the photo is safe and in the gallery;
  2. Look: the preset renders on a second, lower-priority thread and
     atomically replaces the JPEG; only then is the photo queued for upload.
     A new capture never waits for a render, and renders a crash interrupted
     are redone at the next start.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime
import ctypes
import gc
import hashlib
import io
import json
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
    shutter_mono: float | None = None  # time.monotonic() when the shutter was pressed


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


_NO_JOB: Any = object()


@dataclass
class _RenderTask:
    """Stage 2: render the Look onto an already-saved cleaned photo."""

    photo_id: int
    jpeg_path: Path
    thumb_path: Path
    sidecar_path: Path
    source_path: Path
    img: Image.Image | None
    look_id: str
    look_strength: float
    captured_dt: datetime
    date_stamp: bool
    seed: int
    frames_enabled: bool
    artifacts_enabled: bool
    jpeg_quality: int
    exif_bytes: bytes
    enqueue_upload: bool
    t_start: float
    shutter_mono: float | None = None


def _encode_jpeg(img: Image.Image, quality: int, exif_bytes: bytes) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False, exif=exif_bytes)
    return buf.getvalue()


def _save_thumb(img: Image.Image, path: Path) -> None:
    thumb = img.copy()
    thumb.thumbnail((160, 120), Image.Resampling.BILINEAR)
    atomic_save_jpeg(thumb, path, quality=84)


def _release_memory() -> None:
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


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
        self._active_jobs = 0  # captures not yet fully finished (quick save + Look render)
        self._saving = 0  # captures not yet saved as a quick JPEG
        self._render_q: deque[_RenderTask] = deque()
        self._render_ev = threading.Event()
        self._render_thread: threading.Thread | None = None
        self._rendering_now = 0
        self.last_quick_sec: float = 0.0
        self.last_render_sec: float = 0.0
        self.last_saved_path: Path | None = None
        self.last_thumb_path: Path | None = None
        self.last_error: str | None = None
        self.last_process_sec: float = 0.0
        self.total_saved: int = 0

    def set_look_hook(self, hook: LookHook) -> None:
        self._look_hook = hook

    def start(self) -> None:
        self._stop_ev.clear()
        # queued before the thread starts, so wait_idle() never misses recovered renders
        self._recover_pending_renders()
        self._thread = threading.Thread(target=self._run, name="processing-worker", daemon=True)
        self._thread.start()
        self._render_thread = threading.Thread(target=self._run_renders, name="look-render", daemon=True)
        self._render_thread.start()

    def submit(self, job: CaptureJob) -> bool:
        try:
            with self._state_lock:
                self._active_jobs += 1
                self._saving += 1
            self._queue.put(job, timeout=0.5)
            return True
        except queue.Full:
            with self._state_lock:
                self._active_jobs = max(0, self._active_jobs - 1)
                self._saving = max(0, self._saving - 1)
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
        """Quick-save thread: every capture is saved as soon as it arrives."""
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
                self._job_finished()
            finally:
                with self._state_lock:
                    self._saving = max(0, self._saving - 1)
                self._queue.task_done()

    def _run_renders(self) -> None:
        """Look-render thread, at lower CPU priority so quick saves and the live view win."""
        try:
            import os

            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)  # Linux: per-thread nice
        except (AttributeError, OSError):
            pass
        while not self._stop_ev.is_set():
            if not self._render_ev.wait(timeout=0.25):
                continue
            task = self._pop_render()
            if task is None:
                continue
            try:
                self._render_look(task)
            except Exception as exc:
                log.exception("Look render failed for %s: %s", task.jpeg_path.name, exc)
                self.last_error = f"Look render failed: {exc}"
                self._give_up_render(task, str(exc))
            finally:
                with self._state_lock:
                    self._rendering_now = 0
                self._job_finished()

    # ------------------------------------------------------------------ bookkeeping

    def _job_finished(self) -> None:
        with self._state_lock:
            self._active_jobs = max(0, self._active_jobs - 1)

    def _pop_render(self) -> "_RenderTask | None":
        with self._state_lock:
            if not self._render_q:
                self._render_ev.clear()
                return None
            self._rendering_now = 1
            return self._render_q.popleft()

    def _push_render(self, task: "_RenderTask") -> None:
        with self._state_lock:
            self._render_q.append(task)
            self._render_ev.set()

    @property
    def saving_count(self) -> int:
        """Captures not yet saved as a quick JPEG (what the "Saving" chip shows)."""
        with self._state_lock:
            return self._saving

    @property
    def rendering_count(self) -> int:
        """Saved photos whose Look is still rendering ("developing")."""
        with self._state_lock:
            return len(self._render_q) + self._rendering_now

    # ------------------------------------------------------------------ stage 1: quick cleaned JPEG

    def _process_one(self, job: CaptureJob) -> None:
        t0 = time.perf_counter()
        arr = job.image_rgb

        # 1. Optional raw DNG atomic move
        saved_dng_path: str | None = None
        if job.dng_temp_path is not None and job.dng_temp_path.exists():
            atomic_move_file(job.dng_temp_path, job.paths.dng_path)
            saved_dng_path = str(job.paths.dng_path)

        # 2. Unfiltered capture (the ISP output exactly as the camera produced it) is
        #    written right after the quick JPEG, so it doesn't delay the photo
        clean_cfg = self._cfg.camera.still.clean
        saved_unfiltered: str | None = None
        if job.save_original and job.paths.unfiltered_path is not None:
            saved_unfiltered = str(job.paths.unfiltered_path)

        # 3. Area downscale (averages sensor noise), then flat-field on the smaller image
        target_mp = _TARGET_MP.get(job.image_size, clean_cfg.target_megapixels)
        img = downscale_area(Image.fromarray(arr), target_mp)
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

        needs_look = self._look_hook is not None and (job.look_id != "none" or job.date_stamp)

        saved_orig_path: str | None = None
        # 5. Quick JPEG: the cleaned image, saved now so the photo is safe and visible;
        #    the Look render replaces it atomically in the background (stage 2)
        exp_us = int(job.metadata.get("ExposureTime", 0))
        gain = float(job.metadata.get("AnalogueGain", 1.0))
        iso = analogue_gain_to_iso(gain, self._cfg.camera.iso_gain_map)
        exif_bytes = build_exif_bytes(
            captured_dt=job.captured_dt,
            software=f"RetroCam {self._cfg.app.version}",
            exposure_us=exp_us,
            iso=iso,
        )
        jpg_bytes = _encode_jpeg(img, job.jpeg_quality, exif_bytes)
        atomic_write_bytes(job.paths.jpeg_path, jpg_bytes)
        shutter_to_saved = time.monotonic() - job.shutter_mono if job.shutter_mono is not None else None
        # Cleaned original (no Look) next to the final image: same bytes, no second encode
        if job.save_original and job.look_id != "none":
            atomic_write_bytes(job.paths.orig_path, jpg_bytes)
            saved_orig_path = str(job.paths.orig_path)
        _save_thumb(img, job.paths.thumb_path)
        sha256 = hashlib.sha256(jpg_bytes).hexdigest()
        size_bytes = len(jpg_bytes)
        final_w, final_h = img.size
        quick_sec = time.perf_counter() - t0

        # 6. Sidecar JSON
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
                "jpeg_quality": job.jpeg_quality,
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
        sidecar["render"] = {
            "state": "pending" if needs_look else "done",
            "quick_sec": round(quick_sec, 3),
            "render_sec": None,
            "shutter_to_saved_sec": _round_or_none(shutter_to_saved, 3),
            "shutter_to_final_sec": None if needs_look else _round_or_none(shutter_to_saved, 3),
        }
        write_sidecar(job.paths.sidecar_path, sidecar)

        # 7. SQLite WAL index; the upload is queued only once the final JPEG exists
        photo_id = self._db.insert_photo(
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
            render_pending=needs_look,
        )

        self.last_saved_path = job.paths.jpeg_path
        self.last_thumb_path = job.paths.thumb_path
        self.last_error = None
        self.last_quick_sec = quick_sec
        if saved_unfiltered is not None and job.paths.unfiltered_path is not None:
            atomic_save_jpeg(Image.fromarray(arr), job.paths.unfiltered_path, quality=95)
        del arr
        self.total_saved += 1
        log.info(
            "Saved %s (%dx%d, %.1f KB) in %.3fs, %s after the shutter%s",
            job.paths.jpeg_path.name, final_w, final_h, size_bytes / 1024.0, quick_sec,
            f"{shutter_to_saved:.2f}s" if shutter_to_saved is not None else "?",
            "; Look rendering in background" if needs_look else "",
        )
        if needs_look:
            self._push_render(
                _RenderTask(
                    photo_id=photo_id,
                    jpeg_path=job.paths.jpeg_path,
                    thumb_path=job.paths.thumb_path,
                    sidecar_path=job.paths.sidecar_path,
                    source_path=job.paths.orig_path if saved_orig_path else job.paths.jpeg_path,
                    img=img,
                    look_id=job.look_id,
                    look_strength=job.look_strength,
                    captured_dt=job.captured_dt,
                    date_stamp=job.date_stamp,
                    seed=job.render_seed,
                    frames_enabled=job.frames_enabled,
                    artifacts_enabled=job.artifacts_enabled,
                    jpeg_quality=job.jpeg_quality,
                    exif_bytes=exif_bytes,
                    enqueue_upload=job.enqueue_upload,
                    t_start=t0,
                    shutter_mono=job.shutter_mono,
                )
            )
        else:
            self.last_process_sec = quick_sec
            self._job_finished()
            _release_memory()

    # ------------------------------------------------------------------ stage 2: Look render

    def _render_look(self, task: "_RenderTask") -> None:
        t_r = time.perf_counter()
        img = task.img
        if img is None:  # recovered after a crash: re-render from the cleaned file on disk
            with Image.open(task.source_path) as im:
                img = im.convert("RGB")
        task.img = None

        jpeg_quality = task.jpeg_quality
        preset = self._cfg.presets.presets.get(task.look_id)
        if preset is not None and preset.jpeg_quality_override is not None:
            jpeg_quality = int(preset.jpeg_quality_override)
        assert self._look_hook is not None
        try:
            img = self._look_hook(
                img,
                task.look_id,
                task.look_strength,
                task.captured_dt,
                task.date_stamp,
                seed=task.seed,
                frames_enabled=task.frames_enabled,
                artifacts_enabled=task.artifacts_enabled,
                polaroid_frame=task.frames_enabled,
                catalogue=self._cfg.presets,
            )
        except TypeError:
            img = self._look_hook(img, task.look_id, task.look_strength, task.captured_dt, task.date_stamp)

        jpg_bytes = _encode_jpeg(img, jpeg_quality, task.exif_bytes)
        atomic_write_bytes(task.jpeg_path, jpg_bytes)  # atomic replace of the quick JPEG
        tw = 160
        th = max(80, int(round(160 * img.size[1] / max(1, img.size[0]))))
        atomic_save_jpeg(img.resize((tw, th), Image.Resampling.BILINEAR), task.thumb_path, quality=84)
        sha256 = hashlib.sha256(jpg_bytes).hexdigest()
        size_bytes = len(jpg_bytes)
        w, h = img.size
        render_sec = time.perf_counter() - t_r
        to_final = time.monotonic() - task.shutter_mono if task.shutter_mono is not None else None

        self._update_sidecar_after_render(
            task.sidecar_path,
            {"width": w, "height": h, "size_bytes": size_bytes, "sha256": sha256},
            jpeg_quality,
            {"state": "done", "render_sec": round(render_sec, 3), "shutter_to_final_sec": _round_or_none(to_final, 3)},
        )
        self._db.finish_render(
            task.photo_id, width=w, height=h, size_bytes=size_bytes, sha256=sha256,
            enqueue_upload=task.enqueue_upload,
        )
        self.last_thumb_path = task.thumb_path
        self.last_render_sec = render_sec
        self.last_process_sec = time.perf_counter() - task.t_start
        log.info(
            "Rendered %s look %s in %.2fs, final %s after the shutter", task.jpeg_path.name, task.look_id,
            render_sec, f"{to_final:.2f}s" if to_final is not None else "?",
        )
        del img, jpg_bytes
        _release_memory()

    def _give_up_render(self, task: "_RenderTask", error: str) -> None:
        """Keep the cleaned photo (it is a valid JPEG) and upload that instead."""
        try:
            data = task.jpeg_path.read_bytes()
            with Image.open(io.BytesIO(data)) as im:
                w, h = im.size
            self._update_sidecar_after_render(
                task.sidecar_path,
                {"width": w, "height": h, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()},
                task.jpeg_quality,
                {"state": "failed", "error": error[:300]},
            )
            self._db.finish_render(
                task.photo_id, width=w, height=h, size_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(), enqueue_upload=task.enqueue_upload,
            )
        except Exception as exc:
            log.error("Could not finalise %s after failed render: %s", task.jpeg_path, exc)

    @staticmethod
    def _update_sidecar_after_render(
        path: Path, files: dict[str, Any], jpeg_quality: int, render: dict[str, Any]
    ) -> None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        payload.setdefault("files", {}).update(files)
        payload.setdefault("settings", {})["jpeg_quality"] = jpeg_quality
        payload.setdefault("render", {}).update(render)
        write_sidecar(path, payload)

    def _recover_pending_renders(self) -> None:
        """Re-queue Look renders that a crash or power cut interrupted."""
        if self._look_hook is None:
            return
        try:
            pending = self._db.list_pending_renders()
        except Exception as exc:
            log.warning("Could not list pending renders: %s", exc)
            return
        for rec in pending:
            try:
                sc = json.loads(Path(rec.sidecar_path).read_text(encoding="utf-8"))
                st = sc.get("settings", {})
                cam = sc.get("camera", {})
                captured = datetime.fromisoformat(sc.get("captured_at", rec.captured_at))
                src = Path(rec.orig_path) if rec.orig_path and Path(rec.orig_path).exists() else Path(rec.abs_path)
                task = _RenderTask(
                    photo_id=rec.id,
                    jpeg_path=Path(rec.abs_path),
                    thumb_path=Path(rec.thumb_path),
                    sidecar_path=Path(rec.sidecar_path),
                    source_path=src,
                    img=None,
                    look_id=st.get("look", rec.look_id),
                    look_strength=float(st.get("look_strength", rec.look_strength)),
                    captured_dt=captured,
                    date_stamp=bool(st.get("date_stamp", False)),
                    seed=int(st.get("preset_seed", rec.render_seed)),
                    frames_enabled=bool(st.get("frames_enabled", True)),
                    artifacts_enabled=bool(st.get("artifacts_enabled", True)),
                    jpeg_quality=int(st.get("jpeg_quality", self._cfg.camera.still.jpeg_quality)),
                    exif_bytes=build_exif_bytes(
                        captured_dt=captured,
                        software=f"RetroCam {self._cfg.app.version}",
                        exposure_us=int(cam.get("exposure_us") or 0),
                        iso=int(cam.get("iso") or 0),
                    ),
                    enqueue_upload=sc.get("sync", {}).get("status") == "pending",
                    t_start=time.perf_counter(),
                )
            except Exception as exc:
                log.error("Cannot recover render for %s: %s", rec.abs_path, exc)
                continue
            with self._state_lock:
                self._active_jobs += 1
            self._push_render(task)
            log.info("Recovered unfinished Look render for %s", rec.rel_path)

    def stop(self) -> None:
        self._stop_ev.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._render_ev.set()
        for t in (self._thread, self._render_thread):
            if t is not None and t.is_alive():
                t.join(timeout=5.0)
