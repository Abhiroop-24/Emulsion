"""DCIM path layout and collision-free filename allocation.

Layout: ~/DCIM/YYYYMMDD/IMG_0001.jpg (+ IMG_0001.json sidecar, IMG_0001_orig.jpg
cleaned original, IMG_0001_unfiltered.jpg, IMG_0001.dng). The number is a
camera-style counter that keeps counting across days, restarts and deletions
(stored in DCIM/.img_counter) and wraps from 9999 back to 0001. A photo taken
before the clock was set keeps the normal name; its sidecar says clock_unsynced.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import threading

from retrocam.storage.atomic import atomic_write_text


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


COUNTER_FILE = ".img_counter"
MAX_NUMBER = 9999
_NUM_RE = re.compile(r"^IMG_(\d{4})(?:_|\.|$)")

_ALLOC_LOCK = threading.Lock()
_RESERVED_KEYS: set[str] = set()
_LAST_NUMBER: dict[str, int] = {}


def _scan_highest_number(dcim_dir: Path) -> int:
    """Highest IMG_NNNN number on the card (only run once per process)."""
    best = 0
    try:
        for day in dcim_dir.iterdir():
            if not day.is_dir():
                continue
            for f in day.iterdir():
                m = _NUM_RE.match(f.name)
                if m:
                    best = max(best, int(m.group(1)))
    except OSError:
        pass
    return best


def _read_counter(dcim_dir: Path) -> int:
    try:
        return int((dcim_dir / COUNTER_FILE).read_text().strip() or 0)
    except (OSError, ValueError):
        return 0


def _taken(day_dir: Path, stem: str) -> bool:
    return any((day_dir / f"{stem}{ext}").exists() for ext in (".jpg", ".json", ".dng", "_orig.jpg"))


def allocate_photo_paths(
    dcim_dir: Path,
    thumbs_dir: Path,
    now: datetime | None = None,
    clock_synced: bool = True,
) -> PhotoPaths:
    """Allocate the next free ~/DCIM/YYYYMMDD/IMG_NNNN paths; never overwrites a file."""
    dt = now or datetime.now()
    date_folder = dt.strftime("%Y%m%d")
    day_dir = dcim_dir / date_folder
    key_dir = str(dcim_dir.resolve())
    with _ALLOC_LOCK:
        day_dir.mkdir(parents=True, exist_ok=True)
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        last = _LAST_NUMBER.get(key_dir)
        if last is None:
            last = max(_read_counter(dcim_dir), _scan_highest_number(dcim_dir))
        num = last
        for _ in range(MAX_NUMBER):
            num = num % MAX_NUMBER + 1
            stem = f"IMG_{num:04d}"
            if f"{key_dir}/{date_folder}/{stem}" not in _RESERVED_KEYS and not _taken(day_dir, stem):
                break
        else:  # pragma: no cover - 9999 photos in one day folder
            raise RuntimeError(f"No free IMG_NNNN name left in {day_dir}")
        _RESERVED_KEYS.add(f"{key_dir}/{date_folder}/{stem}")
        _LAST_NUMBER[key_dir] = num
        try:
            atomic_write_text(dcim_dir / COUNTER_FILE, f"{num}\n")
        except OSError:
            pass  # the folder scan still finds the number next start

        return PhotoPaths(
            stem=stem,
            date_folder=date_folder,
            jpeg_path=day_dir / f"{stem}.jpg",
            sidecar_path=day_dir / f"{stem}.json",
            thumb_path=thumbs_dir / f"{date_folder}_{stem}_thumb.jpg",
            dng_path=day_dir / f"{stem}.dng",
            orig_path=day_dir / f"{stem}_orig.jpg",
            rel_path=f"{date_folder}/{stem}.jpg",
            unfiltered_path=day_dir / f"{stem}_unfiltered.jpg",
        )
