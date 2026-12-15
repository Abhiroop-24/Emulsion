"""JSON sidecar serialization per captured photo."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from retrocam.storage.atomic import atomic_write_text


def build_sidecar_payload(
    *,
    filename: str,
    rel_path: str,
    captured_at_iso: str,
    clock_unsynced: bool,
    camera_meta: dict[str, Any],
    settings_used: dict[str, Any],
    files_info: dict[str, Any],
    sync_info: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "filename": filename,
        "rel_path": rel_path,
        "captured_at": captured_at_iso,
        "clock_unsynced": clock_unsynced,
        "camera": camera_meta,
        "settings": settings_used,
        "files": files_info,
        "sync": sync_info,
    }


def write_sidecar(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=False) + "\n")
