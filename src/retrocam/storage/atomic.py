"""Atomic file writing with fsync + rename + parent directory fsync."""

from __future__ import annotations

import os
from pathlib import Path
import uuid
from PIL import Image


def fsync_dir(directory: Path) -> None:
    """Fsync a directory fd so renamed entries survive sudden power loss."""
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        fsync_dir(target.parent)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def atomic_write_text(target: Path, text: str) -> None:
    atomic_write_bytes(target, text.encode("utf-8"))


def atomic_save_jpeg(
    img: Image.Image,
    target: Path,
    *,
    quality: int = 92,
    exif_bytes: bytes = b"",
) -> None:
    """Encode Pillow Image directly to temp file, fsync, replace, and fsync directory."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        save_kwargs: dict[str, object] = {"format": "JPEG", "quality": quality, "optimize": False}
        if exif_bytes:
            save_kwargs["exif"] = exif_bytes
        with open(tmp, "wb") as fh:
            img.save(fh, **save_kwargs)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        fsync_dir(target.parent)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def atomic_move_file(src: Path, target: Path) -> None:
    """Move a temp file onto target safely with fsync on target & parent dir."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if src.parent.resolve() == target.parent.resolve():
        fd = os.open(str(src), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(src, target)
        fsync_dir(target.parent)
    else:
        data = src.read_bytes()
        atomic_write_bytes(target, data)
        try:
            src.unlink()
        except OSError:
            pass
