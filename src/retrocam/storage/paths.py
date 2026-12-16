"""DCIM path layout and collision-free filename allocation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import threading


@dataclass(frozen=True)
class PhotoPaths:
    stem: str
    date_folder: str
    jpeg_path: Path
    sidecar_path: Path
    thumb_path: Path
    dng_path: Path
    orig_path: Path
    rel_path: str
    unfiltered_path: Path | None = None


_ALLOC_LOCK = threading.Lock()
_RESERVED_KEYS: set[str] = set()


def allocate_photo_paths(
    dcim_dir: Path,
    thumbs_dir: Path,
    now: datetime | None = None,
    clock_synced: bool = True,
) -> PhotoPaths:
    """Allocate unique ~/DCIM/YYYY-MM-DD/IMG_YYYYMMDD_HHMMSS[_NN].jpg paths without overwriting."""
    dt = now or datetime.now()
    date_folder = dt.strftime("%Y-%m-%d")
    day_dir = dcim_dir / date_folder
    with _ALLOC_LOCK:
        day_dir.mkdir(parents=True, exist_ok=True)
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        base = f"IMG_{dt.strftime('%Y%m%d_%H%M%S')}"
        if not clock_synced:
            base = f"{base}_UNSYNC"

        candidate = base
        counter = 1
        while (
            f"{date_folder}/{candidate}" in _RESERVED_KEYS
            or (day_dir / f"{candidate}.jpg").exists()
            or (day_dir / f"{candidate}.json").exists()
            or (day_dir / f"{candidate}.dng").exists()
        ):
            candidate = f"{base}_{counter:02d}"
            counter += 1
        _RESERVED_KEYS.add(f"{date_folder}/{candidate}")

        jpeg_path = day_dir / f"{candidate}.jpg"
        sidecar_path = day_dir / f"{candidate}.json"
        dng_path = day_dir / f"{candidate}.dng"
        orig_path = day_dir / f"{candidate}_orig.jpg"
        thumb_path = thumbs_dir / f"{candidate}_thumb.jpg"
        return PhotoPaths(
            stem=candidate,
            date_folder=date_folder,
            jpeg_path=jpeg_path,
            sidecar_path=sidecar_path,
            thumb_path=thumb_path,
            dng_path=dng_path,
            orig_path=orig_path,
            rel_path=f"{date_folder}/{candidate}.jpg",
            unfiltered_path=day_dir / f"{candidate}_unfiltered.jpg",
        )
