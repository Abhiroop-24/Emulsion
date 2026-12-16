"""Background rclone cloud sync worker with SQLite queue, backoff, bwlimit, and verification."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import random
import socket
import subprocess
import threading
import time
from typing import Callable, Protocol

from retrocam.config.schema import SyncSettings
from retrocam.storage import QueueJob, StorageDB, atomic_write_text

log = logging.getLogger("retrocam.sync.rclone")


@dataclass(frozen=True)
class RemoteFileInfo:
    size: int
    md5: str | None = None
    sha1: str | None = None


class RcloneRunner(Protocol):
    """Abstract rclone transport for real CLI or deterministic tests."""

    def is_remote_configured(self, remote_name: str) -> bool:
        ...

    def upload_file(self, local_path: Path, remote_spec: str, bwlimit_kbps: int) -> tuple[bool, str]:
        ...

    def stat_remote(self, remote_spec: str) -> RemoteFileInfo | None:
        ...


class CliRcloneRunner:
    """Subprocess wrapper around system rclone binary (no secrets stored)."""

    def is_remote_configured(self, remote_name: str) -> bool:
        if remote_name.startswith("/"):
            return True
        try:
            r = subprocess.run(["rclone", "listremotes"], capture_output=True, text=True, timeout=5.0)
            if r.returncode != 0:
                return False
            target = f"{remote_name.rstrip(':')}:"
            return target in [line.strip() for line in r.stdout.splitlines()]
        except Exception:
            return False

    def upload_file(self, local_path: Path, remote_spec: str, bwlimit_kbps: int) -> tuple[bool, str]:
        cmd = [
            "rclone",
            "copyto",
            str(local_path),
            remote_spec,
            f"--bwlimit={int(bwlimit_kbps)}k",
            "--contimeout=10s",
            "--timeout=30s",
            "--retries=1",
            "--low-level-retries=1",
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120.0)
            if r.returncode == 0:
                return True, ""
            return False, (r.stderr.strip() or f"rclone exit {r.returncode}")
        except Exception as exc:
            return False, str(exc)

    def stat_remote(self, remote_spec: str) -> RemoteFileInfo | None:
        try:
            r = subprocess.run(
                ["rclone", "lsjson", "--hash", remote_spec],
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            if r.returncode != 0:
                return None
            items = json.loads(r.stdout or "[]")
            if not isinstance(items, list) or not items:
                return None
            item = items[0]
            hashes = item.get("Hashes") or {}
            return RemoteFileInfo(
                size=int(item.get("Size", -1)),
                md5=hashes.get("md5") or hashes.get("MD5"),
                sha1=hashes.get("sha1") or hashes.get("SHA-1"),
            )
        except Exception:
            return None


def validate_local_upload_candidate(job: QueueJob) -> tuple[bool, str | None, str | None]:
    """Verify local file exists, matches recorded byte size & SHA-256, and has valid JPEG SOI/EOI."""
    p = Path(job.local_path)
    if not p.exists():
        return False, "Local file missing", None
    try:
        data = p.read_bytes()
    except OSError as exc:
        return False, f"Read error: {exc}", None
    if len(data) != job.expected_size:
        return False, f"Corrupted/partial size ({len(data)} != {job.expected_size})", None
    if len(data) < 4 or data[:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
        return False, "Corrupted JPEG markers", None
    digest = hashlib.sha256(data).hexdigest()
    if digest != job.expected_sha256:
        return False, "SHA-256 mismatch on local file", None
    md5_hex = hashlib.md5(data).hexdigest()
    return True, None, md5_hex


BACKOFF_SCHEDULE = (5.0, 15.0, 45.0, 120.0, 300.0, 600.0, 900.0)
OFFLINE_RECHECK_SEC = 10.0  # cheap probe; resume within ~10 s of Wi-Fi coming back


def compute_backoff_sec(attempts: int, jitter: float = 0.0) -> float:
    """5 s, 15 s, 45 s, 2 min, 5 min, 10 min, then every 15 min; +/- jitter fraction."""
    idx = max(0, min(len(BACKOFF_SCHEDULE) - 1, attempts))
    base = BACKOFF_SCHEDULE[idx]
    if jitter > 0:
        base *= 1.0 + random.uniform(-jitter, jitter)
    return base


def internet_reachable(host: str = "www.googleapis.com", port: int = 443, timeout: float = 3.0) -> bool:
    """Cheap check (DNS + TCP connect) before spending an rclone attempt."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def offline_reason() -> str:
    """Why the probe failed, for the log: no network at all, or a network without internet."""
    try:
        with open("/proc/net/route", encoding="ascii") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) > 2 and parts[1] == "00000000":
                    return f"no internet on {parts[0]}"
    except OSError:
        return "no internet"
    return "no Wi-Fi"


class RcloneSyncWorker:
    """Daemon worker syncing queued photos to dated Google Drive folders via rclone."""

    def __init__(
        self,
        settings: SyncSettings,
        db: StorageDB,
        runner: RcloneRunner | None = None,
        connectivity: Callable[[], bool] | None = None,
    ) -> None:
        self._settings = settings
        self._db = db
        self._runner = runner or CliRcloneRunner()
        if connectivity is None:
            # a local-folder "remote" (tests, USB disk) needs no network
            connectivity = (lambda: True) if settings.remote_name.startswith("/") else internet_reachable
        self._connectivity = connectivity
        self.online = True
        self._next_online_check = 0.0
        self._enabled = settings.enabled
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.total_uploaded: int = 0

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def start(self) -> None:
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run, name="rclone-sync", daemon=True)
        self._thread.start()

    def _remote_spec(self, rel_path: str) -> str:
        # Support both named rclone remote ("gdrive") and local dir path ("/tmp/remote") in tests
        if self._settings.remote_name.startswith("/"):
            base = self._settings.remote_name.rstrip("/")
            folder = self._settings.remote_folder.strip("/")
            return f"{base}/{folder}/{rel_path}" if folder else f"{base}/{rel_path}"
        remote = self._settings.remote_name.rstrip(":")
        folder = self._settings.remote_folder.strip("/")
        return f"{remote}:{folder}/{rel_path}" if folder else f"{remote}:{rel_path}"

    def process_once(self, now_ts: float | None = None) -> bool:
        """Attempt one queued upload job. Returns True if a job was processed."""
        if not self._enabled:
            return False
        now = time.time() if now_ts is None else now_ts
        if self._db.count_due_uploads(now_ts=now) == 0:
            return False
        # Offline: wait without using up retries; on reconnect, retry failed uploads at once
        if not self.online and now < self._next_online_check:
            return False
        reachable = self._connectivity()
        if not reachable:
            if self.online:
                log.info("Offline (%s): uploads paused, %d waiting", offline_reason(),
                         self._db.count_due_uploads(now_ts=now))
            self.online = False
            self.last_error = "Offline"
            self._next_online_check = now + OFFLINE_RECHECK_SEC
            return False
        if not self.online:
            n = self._db.retry_failed_now(now_ts=now)
            log.info("Back online: resuming uploads (%d failed uploads retried now)", n)
            self.online = True
            self.last_error = None
        job = self._db.claim_next_upload(now_ts=now_ts)
        if job is None:
            return False

        ok_local, err_local, local_md5 = validate_local_upload_candidate(job)
        if not ok_local:
            log.error("Permanent failure for %s: %s", job.local_path, err_local)
            self.last_error = err_local
            self._db.mark_upload_failed(
                job.id,
                job.photo_id,
                err_local or "Invalid file",
                permanent=True,
                now_ts=now_ts,
            )
            return True

        if not self._runner.is_remote_configured(self._settings.remote_name):
            msg = f"rclone remote '{self._settings.remote_name}' not configured"
            self.last_error = msg
            self._db.mark_upload_failed(
                job.id,
                job.photo_id,
                msg,
                permanent=False,
                backoff_sec=60.0,
                now_ts=now_ts,
            )
            return True

        dest = self._remote_spec(job.remote_rel_path)
        ok_up, up_err = self._runner.upload_file(Path(job.local_path), dest, self._settings.bwlimit_kbps)
        if not ok_up:
            backoff = compute_backoff_sec(job.attempts, jitter=0.2)
            self.last_error = up_err or "Upload failed"
            log.warning("Upload retry in %.0fs for %s: %s", backoff, job.remote_rel_path, self.last_error)
            self._db.mark_upload_failed(
                job.id,
                job.photo_id,
                self.last_error,
                permanent=False,
                backoff_sec=backoff,
                now_ts=now_ts,
            )
            return True

        info = self._runner.stat_remote(dest)
        if info is None or info.size != job.expected_size:
            msg = f"Remote size verification failed ({info.size if info else 'missing'} != {job.expected_size})"
            self.last_error = msg
            self._db.mark_upload_failed(
                job.id,
                job.photo_id,
                msg,
                permanent=False,
                backoff_sec=compute_backoff_sec(job.attempts, jitter=0.2),
                now_ts=now_ts,
            )
            return True

        if info.md5 and local_md5 and info.md5.lower() != local_md5.lower():
            msg = "Remote MD5 checksum mismatch"
            self.last_error = msg
            self._db.mark_upload_failed(
                job.id,
                job.photo_id,
                msg,
                permanent=False,
                backoff_sec=compute_backoff_sec(job.attempts, jitter=0.2),
                now_ts=now_ts,
            )
            return True

        self._db.mark_upload_done(job.id, job.photo_id, info.size)
        self._update_sidecar_sync_status(job.photo_id, "synced")
        self.total_uploaded += 1
        self.last_error = None
        log.info("Verified upload %s -> %s (%d B)", job.remote_rel_path, dest, info.size)

        if self._settings.delete_after_upload:
            try:
                Path(job.local_path).unlink(missing_ok=True)
            except OSError as exc:
                log.warning("delete_after_upload skipped for %s: %s", job.local_path, exc)
        return True

    def _update_sidecar_sync_status(self, photo_id: int, status: str) -> None:
        rec = self._db.get_photo(photo_id)
        if rec is None:
            return
        sp = Path(rec.sidecar_path)
        if not sp.exists():
            return
        try:
            payload = json.loads(sp.read_text(encoding="utf-8"))
            payload.setdefault("sync", {})["status"] = status
            atomic_write_text(sp, json.dumps(payload, indent=2) + "\n")
        except Exception:
            pass

    def _run(self) -> None:
        while not self._stop_ev.is_set():
            did_work = False
            try:
                did_work = self.process_once()
            except Exception as exc:
                log.exception("Sync worker loop error: %s", exc)
                self.last_error = str(exc)
            if not did_work:
                self._stop_ev.wait(float(self._settings.poll_interval_sec))

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
