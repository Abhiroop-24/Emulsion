"""SQLite WAL photo index and persistent rclone upload queue."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any


@dataclass(frozen=True)
class PhotoRecord:
    id: int
    filename: str
    rel_path: str
    abs_path: str
    thumb_path: str
    dng_path: str | None
    orig_path: str | None
    sidecar_path: str
    captured_at: str
    clock_unsynced: bool
    width: int
    height: int
    size_bytes: int
    sha256: str
    look_id: str
    look_strength: float
    scene_mode: str
    iso: int
    shutter_us: int
    ev: float
    wb_label: str
    zoom: float
    sync_status: str
    render_seed: int = 0
    render_state: str = "done"  # "pending": quick cleaned JPEG saved, Look still rendering
    favorite: bool = False


@dataclass(frozen=True)
class QueueJob:
    id: int
    photo_id: int
    local_path: str
    remote_rel_path: str
    status: str
    attempts: int
    next_retry_at: float
    last_error: str | None
    expected_size: int
    expected_sha256: str


_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    rel_path TEXT NOT NULL UNIQUE,
    abs_path TEXT NOT NULL,
    thumb_path TEXT NOT NULL,
    dng_path TEXT,
    orig_path TEXT,
    sidecar_path TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    clock_unsynced INTEGER NOT NULL DEFAULT 0,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    look_id TEXT NOT NULL,
    look_strength REAL NOT NULL,
    scene_mode TEXT NOT NULL,
    iso INTEGER NOT NULL,
    shutter_us INTEGER NOT NULL,
    ev REAL NOT NULL,
    wb_label TEXT NOT NULL,
    zoom REAL NOT NULL,
    sync_status TEXT NOT NULL DEFAULT 'pending',
    render_seed INTEGER NOT NULL DEFAULT 0,
    render_state TEXT NOT NULL DEFAULT 'done',
    favorite INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_photos_created ON photos(created_at DESC);

CREATE TABLE IF NOT EXISTS upload_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id INTEGER NOT NULL UNIQUE REFERENCES photos(id) ON DELETE CASCADE,
    local_path TEXT NOT NULL,
    remote_rel_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at REAL NOT NULL DEFAULT 0.0,
    last_error TEXT,
    expected_size INTEGER NOT NULL,
    expected_sha256 TEXT NOT NULL,
    remote_size INTEGER,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_upload_queue_status ON upload_queue(status, next_retry_at);
"""


class StorageDB:
    """Thread-safe SQLite WAL repository for photos and persistent upload queue."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            cols = {str(r[1]) for r in self._conn.execute("PRAGMA table_info(photos)").fetchall()}
            if "render_seed" not in cols:
                self._conn.execute("ALTER TABLE photos ADD COLUMN render_seed INTEGER NOT NULL DEFAULT 0")
            if "render_state" not in cols:
                self._conn.execute("ALTER TABLE photos ADD COLUMN render_state TEXT NOT NULL DEFAULT 'done'")
            if "favorite" not in cols:
                self._conn.execute("ALTER TABLE photos ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0")
            # Recover any jobs left 'in_progress' after sudden power loss / SIGKILL
            self._conn.execute(
                "UPDATE upload_queue SET status='pending', next_retry_at=0.0, updated_at=? WHERE status='in_progress'",
                (time.time(),),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def insert_photo(
        self,
        *,
        filename: str,
        rel_path: str,
        abs_path: str,
        thumb_path: str,
        dng_path: str | None,
        orig_path: str | None,
        sidecar_path: str,
        captured_at: str,
        clock_unsynced: bool,
        width: int,
        height: int,
        size_bytes: int,
        sha256: str,
        look_id: str,
        look_strength: float,
        scene_mode: str,
        iso: int,
        shutter_us: int,
        ev: float,
        wb_label: str,
        zoom: float,
        enqueue_upload: bool,
        render_seed: int = 0,
        render_pending: bool = False,
    ) -> int:
        """Index a saved photo. With render_pending the upload is held back until
        finish_render() records the final JPEG (only the final image is uploaded)."""
        now = time.time()
        sync_status = "pending" if enqueue_upload else "local"
        if render_pending:
            enqueue_upload = False
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO photos (
                    filename, rel_path, abs_path, thumb_path, dng_path, orig_path, sidecar_path,
                    captured_at, clock_unsynced, width, height, size_bytes, sha256,
                    look_id, look_strength, scene_mode, iso, shutter_us, ev, wb_label, zoom,
                    sync_status, render_seed, render_state, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    filename, rel_path, abs_path, thumb_path, dng_path, orig_path, sidecar_path,
                    captured_at, int(clock_unsynced), width, height, size_bytes, sha256,
                    look_id, look_strength, scene_mode, iso, shutter_us, ev, wb_label, zoom,
                    sync_status, int(render_seed), "pending" if render_pending else "done", now,
                ),
            )
            photo_id = int(cur.lastrowid)
            if enqueue_upload:
                self._conn.execute(
                    """
                    INSERT INTO upload_queue (
                        photo_id, local_path, remote_rel_path, status, attempts,
                        next_retry_at, expected_size, expected_sha256, updated_at
                    ) VALUES (?, ?, ?, 'pending', 0, 0.0, ?, ?, ?)
                    """,
                    (photo_id, abs_path, rel_path, size_bytes, sha256, now),
                )
            self._conn.commit()
            return photo_id

    def finish_render(
        self,
        photo_id: int,
        *,
        width: int,
        height: int,
        size_bytes: int,
        sha256: str,
        enqueue_upload: bool,
    ) -> None:
        """The Look render replaced the quick JPEG: record it, then queue the upload."""
        now = time.time()
        with self._lock:
            r = self._conn.execute("SELECT abs_path, rel_path FROM photos WHERE id=?", (photo_id,)).fetchone()
            if r is None:
                return
            self._conn.execute(
                """UPDATE photos SET width=?, height=?, size_bytes=?, sha256=?, render_state='done',
                   sync_status=? WHERE id=?""",
                (width, height, size_bytes, sha256, "pending" if enqueue_upload else "local", photo_id),
            )
            if enqueue_upload:
                self._conn.execute(
                    """
                    INSERT INTO upload_queue (
                        photo_id, local_path, remote_rel_path, status, attempts,
                        next_retry_at, expected_size, expected_sha256, updated_at
                    ) VALUES (?, ?, ?, 'pending', 0, 0.0, ?, ?, ?)
                    ON CONFLICT(photo_id) DO UPDATE SET status='pending', attempts=0, next_retry_at=0.0,
                        expected_size=excluded.expected_size, expected_sha256=excluded.expected_sha256,
                        updated_at=excluded.updated_at
                    """,
                    (photo_id, r["abs_path"], r["rel_path"], size_bytes, sha256, now),
                )
            self._conn.commit()

    def list_pending_renders(self) -> list[PhotoRecord]:
        """Photos whose Look render never finished (power cut / crash mid-render)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM photos WHERE render_state='pending' ORDER BY id ASC"
            ).fetchall()
        return [self._row_to_photo(r) for r in rows]

    def enqueue_existing_local_photos(self) -> int:
        """Queue any photos saved while sync was off (never one still rendering)."""
        now = time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, abs_path, rel_path, size_bytes, sha256 FROM photos "
                "WHERE sync_status IN ('local', 'failed') AND render_state='done'"
            ).fetchall()
            count = 0
            for r in rows:
                self._conn.execute(
                    """
                    INSERT INTO upload_queue (
                        photo_id, local_path, remote_rel_path, status, attempts,
                        next_retry_at, expected_size, expected_sha256, updated_at
                    ) VALUES (?, ?, ?, 'pending', 0, 0.0, ?, ?, ?)
                    ON CONFLICT(photo_id) DO UPDATE SET status='pending', next_retry_at=0.0, updated_at=excluded.updated_at
                    """,
                    (r["id"], r["abs_path"], r["rel_path"], r["size_bytes"], r["sha256"], now),
                )
                self._conn.execute("UPDATE photos SET sync_status='pending' WHERE id=?", (r["id"],))
                count += 1
            self._conn.commit()
            return count

    def list_photos(self, limit: int = 200, offset: int = 0) -> list[PhotoRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM photos ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._row_to_photo(r) for r in rows]

    def get_photo(self, photo_id: int) -> PhotoRecord | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM photos WHERE id=?", (photo_id,)).fetchone()
        return self._row_to_photo(r) if r is not None else None

    def delete_photo(self, photo_id: int) -> PhotoRecord | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM photos WHERE id=?", (photo_id,)).fetchone()
            if r is None:
                return None
            rec = self._row_to_photo(r)
            self._conn.execute("DELETE FROM photos WHERE id=?", (photo_id,))
            self._conn.commit()
            return rec

    def set_favorite(self, photo_id: int, favorite: bool) -> bool:
        with self._lock:
            cur = self._conn.execute("UPDATE photos SET favorite=? WHERE id=?", (1 if favorite else 0, photo_id))
            self._conn.commit()
            return cur.rowcount > 0

    def photos_version(self) -> tuple[int, int, int, int]:
        """Cheap change marker for polling clients: (count, max id, pending renders, synced)."""
        with self._lock:
            r = self._conn.execute(
                "SELECT COUNT(*) AS c, COALESCE(MAX(id), 0) AS m, "
                "SUM(CASE WHEN render_state='pending' THEN 1 ELSE 0 END) AS p, "
                "SUM(CASE WHEN sync_status='synced' THEN 1 ELSE 0 END) AS s, "
                "SUM(favorite) AS f FROM photos"
            ).fetchone()
        return (int(r["c"] or 0), int(r["m"] or 0), int(r["p"] or 0), int(r["s"] or 0) * 1000 + int(r["f"] or 0))

    def count_photos(self) -> int:
        with self._lock:
            r = self._conn.execute("SELECT COUNT(*) AS c FROM photos").fetchone()
        return int(r["c"]) if r is not None else 0

    def claim_next_upload(self, now_ts: float | None = None) -> QueueJob | None:
        now = time.time() if now_ts is None else now_ts
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM upload_queue
                WHERE status IN ('pending', 'failed') AND next_retry_at <= ?
                ORDER BY id ASC LIMIT 1
                """,
                (now,),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE upload_queue SET status='in_progress', updated_at=? WHERE id=?",
                (now, row["id"]),
            )
            self._conn.execute(
                "UPDATE photos SET sync_status='uploading' WHERE id=?",
                (row["photo_id"],),
            )
            self._conn.commit()
            return QueueJob(
                id=row["id"],
                photo_id=row["photo_id"],
                local_path=row["local_path"],
                remote_rel_path=row["remote_rel_path"],
                status="in_progress",
                attempts=row["attempts"],
                next_retry_at=row["next_retry_at"],
                last_error=row["last_error"],
                expected_size=row["expected_size"],
                expected_sha256=row["expected_sha256"],
            )

    def mark_upload_done(self, job_id: int, photo_id: int, remote_size: int) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "UPDATE upload_queue SET status='done', remote_size=?, last_error=NULL, updated_at=? WHERE id=?",
                (remote_size, now, job_id),
            )
            self._conn.execute(
                "UPDATE photos SET sync_status='synced' WHERE id=?",
                (photo_id,),
            )
            self._conn.commit()

    def mark_upload_failed(
        self,
        job_id: int,
        photo_id: int,
        error: str,
        *,
        permanent: bool = False,
        backoff_sec: float = 10.0,
        now_ts: float | None = None,
    ) -> None:
        now = time.time() if now_ts is None else now_ts
        status = "dead" if permanent else "failed"
        photo_status = "error" if permanent else "failed"
        next_try = now + backoff_sec
        with self._lock:
            self._conn.execute(
                """
                UPDATE upload_queue
                SET status=?, attempts=attempts+1, next_retry_at=?, last_error=?, updated_at=?
                WHERE id=?
                """,
                (status, next_try, error[:400], now, job_id),
            )
            self._conn.execute(
                "UPDATE photos SET sync_status=? WHERE id=?",
                (photo_status, photo_id),
            )
            self._conn.commit()

    def count_due_uploads(self, now_ts: float | None = None) -> int:
        now = time.time() if now_ts is None else now_ts
        with self._lock:
            r = self._conn.execute(
                "SELECT COUNT(*) AS c FROM upload_queue WHERE status IN ('pending', 'failed') AND next_retry_at <= ?",
                (now,),
            ).fetchone()
        return int(r["c"]) if r is not None else 0

    def retry_failed_now(self, now_ts: float | None = None) -> int:
        """Back online: retry failed uploads now instead of waiting out their backoff."""
        now = time.time() if now_ts is None else now_ts
        with self._lock:
            cur = self._conn.execute(
                "UPDATE upload_queue SET next_retry_at=?, updated_at=? WHERE status='failed' AND next_retry_at > ?",
                (now, now, now),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def get_sync_summary(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT sync_status, COUNT(*) AS c FROM photos GROUP BY sync_status"
            ).fetchall()
        out = {"pending": 0, "uploading": 0, "synced": 0, "failed": 0, "local": 0, "error": 0}
        for r in rows:
            out[str(r["sync_status"])] = int(r["c"])
        return out

    @staticmethod
    def _row_to_photo(r: sqlite3.Row) -> PhotoRecord:
        return PhotoRecord(
            id=int(r["id"]),
            filename=str(r["filename"]),
            rel_path=str(r["rel_path"]),
            abs_path=str(r["abs_path"]),
            thumb_path=str(r["thumb_path"]),
            dng_path=r["dng_path"],
            orig_path=r["orig_path"],
            sidecar_path=str(r["sidecar_path"]),
            captured_at=str(r["captured_at"]),
            clock_unsynced=bool(r["clock_unsynced"]),
            width=int(r["width"]),
            height=int(r["height"]),
            size_bytes=int(r["size_bytes"]),
            sha256=str(r["sha256"]),
            look_id=str(r["look_id"]),
            look_strength=float(r["look_strength"]),
            scene_mode=str(r["scene_mode"]),
            iso=int(r["iso"]),
            shutter_us=int(r["shutter_us"]),
            ev=float(r["ev"]),
            wb_label=str(r["wb_label"]),
            zoom=float(r["zoom"]),
            sync_status=str(r["sync_status"]),
            render_seed=int(r["render_seed"]) if "render_seed" in r.keys() else 0,
            render_state=str(r["render_state"]) if "render_state" in r.keys() else "done",
            favorite=bool(r["favorite"]) if "favorite" in r.keys() else False,
        )
