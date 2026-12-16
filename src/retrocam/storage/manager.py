"""High-level storage manager: quota checks, safe deletion, and sidecar sync."""

from __future__ import annotations

import logging
from pathlib import Path
import shutil

from retrocam.storage.db import PhotoRecord, StorageDB

log = logging.getLogger("retrocam.storage.manager")


class StorageManager:
    """Manages DCIM storage limits and photo deletion (never auto-deletes unsynced photos)."""

    def __init__(
        self,
        db: StorageDB,
        dcim_dir: Path,
        thumbs_dir: Path,
        low_space_mb: int = 500,
        critical_space_mb: int = 80,
    ) -> None:
        self.db = db
        self.dcim_dir = dcim_dir
        self.thumbs_dir = thumbs_dir
        self.low_space_mb = low_space_mb
        self.critical_space_mb = critical_space_mb
        self.dcim_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)

    def free_space_mb(self) -> int:
        usage = shutil.disk_usage(self.dcim_dir)
        return int(usage.free // (1024 * 1024))

    def can_capture(self) -> tuple[bool, str | None]:
        free = self.free_space_mb()
        if free < self.critical_space_mb:
            return False, f"Disk critically full ({free} MB free)"
        return True, None

    def is_low_space(self) -> bool:
        return self.free_space_mb() < self.low_space_mb

    def delete_photo_and_files(self, photo_id: int) -> bool:
        rec: PhotoRecord | None = self.db.delete_photo(photo_id)
        if rec is None:
            return False
        unfiltered = None
        if rec.abs_path and rec.abs_path.endswith(".jpg"):
            unfiltered = rec.abs_path[: -len(".jpg")] + "_unfiltered.jpg"
        for path_str in (rec.abs_path, rec.thumb_path, rec.sidecar_path, rec.dng_path, rec.orig_path, unfiltered):
            if not path_str:
                continue
            p = Path(path_str)
            try:
                if p.exists():
                    p.unlink()
            except OSError as exc:
                log.warning("Failed deleting %s: %s", p, exc)
        return True
