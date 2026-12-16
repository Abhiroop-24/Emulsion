"""Phone gallery: a small token-protected web app served by the camera on the local network.

Scan the QR code on the camera (Settings -> Phone gallery, or the phone button in the
gallery) and the phone opens http://<camera-ip>:<port>/?k=<token>. The token is swapped for a
cookie, so the address bar stays clean and bookmarks work. Everything runs on stdlib
(ThreadingHTTPServer); the page, CSS and JS are static files next to this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import logging
import mimetypes
import os
from pathlib import Path
import secrets
import socket
import threading
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse
import zipfile

from retrocam.storage import StorageDB, StorageManager
from retrocam.storage.db import PhotoRecord

log = logging.getLogger("retrocam.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"
COOKIE = "rc_k"
TOKEN_FILE = "phone_gallery_token"
CLIENT_WINDOW_SEC = 45.0
PREVIEW_MIN_INTERVAL = 0.25

_FONT_FILES = {
    "inter-400.otf": ("/usr/share/fonts/opentype/inter/Inter-Regular.otf",),
    "inter-500.otf": ("/usr/share/fonts/opentype/inter/Inter-Medium.otf",),
    "inter-600.otf": ("/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",),
    "mono-500.ttf": (
        "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Medium.ttf",
        "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf",
    ),
}


def local_ip() -> str:
    """IP of the interface carrying the default route (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


@dataclass
class PhoneHooks:
    """What the server may ask of the running camera app (all optional)."""

    request_shutter: Callable[[], None] | None = None
    preview_rgb: Callable[[], Any] | None = None  # -> HxWx3 uint8 numpy array or None
    camera_status: Callable[[], dict[str, Any]] = field(default=lambda: {})
    look_label: Callable[[str], str] = field(default=lambda lid: lid)
    on_new_client: Callable[[str], None] | None = None
    retry_uploads: Callable[[], int] | None = None


class PhoneGallery:
    def __init__(
        self,
        db: StorageDB,
        storage_mgr: StorageManager,
        data_dir: Path,
        hooks: PhoneHooks | None = None,
        *,
        port: int = 8080,
        host: str = "0.0.0.0",
        allow_delete: bool = True,
        remote_shutter: bool = True,
        camera_name: str = "RetroCam",
    ) -> None:
        self.db = db
        self.storage_mgr = storage_mgr
        self.data_dir = Path(data_dir)
        self.hooks = hooks or PhoneHooks()
        self.port = port
        self.host = host
        self.allow_delete = allow_delete
        self.remote_shutter = remote_shutter
        self.camera_name = camera_name
        self.token = self._load_token()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._clients: dict[str, float] = {}
        self._clients_lock = threading.Lock()
        self._preview_lock = threading.Lock()
        self._preview_cache: tuple[float, bytes] = (0.0, b"")
        self.shots_from_phone = 0

    # ---------------------------------------------------------------- token / url

    def _load_token(self) -> str:
        p = self.data_dir / TOKEN_FILE
        try:
            tok = p.read_text(encoding="ascii").strip()
            if len(tok) >= 8:
                return tok
        except OSError:
            pass
        return self._write_new_token()

    def _write_new_token(self) -> str:
        tok = secrets.token_urlsafe(9)[:12]
        p = self.data_dir / TOKEN_FILE
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(tok, encoding="ascii")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, p)
        except OSError as exc:
            log.warning("Could not save phone gallery token: %s", exc)
        return tok

    def rotate_token(self) -> str:
        """New link: phones holding the old one are signed out."""
        self.token = self._write_new_token()
        with self._clients_lock:
            self._clients.clear()
        log.info("Phone gallery: new link issued, old phones signed out")
        return self.token

    def url(self, ip: str | None = None) -> str:
        return f"http://{ip or local_ip()}:{self.port}/?k={self.token}"

    # ---------------------------------------------------------------- lifecycle

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def start(self) -> bool:
        if self._httpd is not None:
            return True
        handler = _make_handler(self)
        try:
            httpd = ThreadingHTTPServer((self.host, self.port), handler)
        except OSError as exc:
            log.error("Phone gallery: cannot listen on port %d: %s", self.port, exc)
            return False
        httpd.daemon_threads = True
        self._httpd = httpd
        self.port = int(httpd.server_address[1])
        self._thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.5},
                                        name="phone-gallery", daemon=True)
        self._thread.start()
        log.info("Phone gallery on port %d", self.port)
        return True

    def stop(self) -> None:
        httpd, self._httpd = self._httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    # ---------------------------------------------------------------- clients

    def note_client(self, ip: str) -> None:
        now = time.monotonic()
        with self._clients_lock:
            seen = self._clients.get(ip)
            self._clients[ip] = now
        if (seen is None or now - seen > CLIENT_WINDOW_SEC * 4) and self.hooks.on_new_client is not None:
            try:
                self.hooks.on_new_client(ip)
            except Exception:  # noqa: BLE001 - UI callback must never break a request
                log.exception("on_new_client failed")

    def active_clients(self) -> int:
        cutoff = time.monotonic() - CLIENT_WINDOW_SEC
        with self._clients_lock:
            return sum(1 for t in self._clients.values() if t >= cutoff)

    # ---------------------------------------------------------------- data

    def photo_json(self, rec: PhotoRecord) -> dict[str, Any]:
        p = Path(rec.abs_path)
        try:
            ver = int(p.stat().st_mtime)
        except OSError:
            ver = 0
        unfiltered = rec.abs_path[: -len(".jpg")] + "_unfiltered.jpg" if rec.abs_path.endswith(".jpg") else ""
        day = rec.rel_path.split("/")[0] if "/" in rec.rel_path else ""
        return {
            "id": rec.id,
            "name": rec.filename,
            "day": day,
            "at": rec.captured_at,
            "look": rec.look_id,
            "lookLabel": self.hooks.look_label(rec.look_id),
            "w": rec.width,
            "h": rec.height,
            "bytes": rec.size_bytes,
            "sync": rec.sync_status,
            "developing": rec.render_state == "pending",
            "fav": rec.favorite,
            "v": ver,
            "hasOrig": bool(rec.orig_path) and Path(rec.orig_path).exists(),
            "hasRaw": bool(unfiltered) and Path(unfiltered).exists(),
        }

    def photo_detail(self, rec: PhotoRecord) -> dict[str, Any]:
        out = self.photo_json(rec)
        try:
            side = json.loads(Path(rec.sidecar_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            side = {}
        cam = side.get("camera") or {}
        st = side.get("settings") or {}
        rnd = side.get("render") or {}
        flash = cam.get("flash") or {}
        out.update(
            {
                "exposureUs": cam.get("exposure_us") or rec.shutter_us,
                "iso": cam.get("iso") or rec.iso,
                "gain": cam.get("analogue_gain"),
                "colourTempK": cam.get("colour_temp_k"),
                "lux": cam.get("lux"),
                "evBias": cam.get("ev_bias"),
                "ev": st.get("ev", rec.ev),
                "wb": st.get("wb", rec.wb_label),
                "scene": st.get("scene_mode", rec.scene_mode),
                "zoom": st.get("zoom", rec.zoom),
                "strength": st.get("look_strength", rec.look_strength),
                "imageSize": st.get("image_size"),
                "flash": bool(flash.get("fired")) if isinstance(flash, dict) else False,
                "savedSec": rnd.get("shutter_to_saved_sec"),
                "finalSec": rnd.get("shutter_to_final_sec"),
                "sensor": cam.get("model"),
                "clockUnsynced": rec.clock_unsynced,
            }
        )
        return out

    def state_json(self) -> dict[str, Any]:
        summary = self.db.get_sync_summary()
        ver = self.db.photos_version()
        status: dict[str, Any] = {}
        try:
            status = dict(self.hooks.camera_status() or {})
        except Exception:  # noqa: BLE001
            log.exception("camera_status hook failed")
        return {
            "name": self.camera_name,
            "photos": ver[0],
            "version": "-".join(str(v) for v in ver),
            "sync": summary,
            "freeMb": self.storage_mgr.free_space_mb(),
            "phones": self.active_clients(),
            "canDelete": self.allow_delete,
            "canShoot": self.remote_shutter and self.hooks.request_shutter is not None,
            "canPreview": self.hooks.preview_rgb is not None,
            "camera": status,
            "serverTime": time.time(),
        }

    def preview_jpeg(self) -> bytes | None:
        if self.hooks.preview_rgb is None:
            return None
        with self._preview_lock:
            ts, data = self._preview_cache
            now = time.monotonic()
            if data and now - ts < PREVIEW_MIN_INTERVAL:
                return data
            frame = self.hooks.preview_rgb()
            if frame is None:
                return data or None
            from PIL import Image

            im = Image.fromarray(frame)
            if im.width > 640:
                im = im.resize((640, int(im.height * 640 / im.width)), Image.BILINEAR)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=70)
            data = buf.getvalue()
            self._preview_cache = (now, data)
            return data


def _make_handler(gallery: PhoneGallery) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "RetroCam"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # quiet: the journal is for camera events
            log.debug("%s " + fmt, self.client_address[0], *args)

        # ---------------- helpers

        def _authed(self, qs: dict[str, list[str]]) -> bool:
            tok = gallery.token
            if qs.get("k", [""])[0] == tok:
                return True
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == COOKIE and secrets.compare_digest(v, tok):
                    return True
            return False

        def _send(self, code: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj, separators=(",", ":")).encode("utf-8"), "application/json",
                       {"Cache-Control": "no-store"})

        def _file(self, path: Path, ctype: str | None = None, *, cache: str = "no-cache",
                  download_name: str | None = None) -> None:
            try:
                data = path.read_bytes()
            except OSError:
                self._json({"error": "not found"}, 404)
                return
            extra = {"Cache-Control": cache}
            if download_name:
                extra["Content-Disposition"] = f'attachment; filename="{download_name}"'
            self._send(200, data, ctype or mimetypes.guess_type(path.name)[0] or "application/octet-stream", extra)

        def _photo(self, pid_s: str) -> PhotoRecord | None:
            try:
                return gallery.db.get_photo(int(pid_s))
            except ValueError:
                return None

        def _read_json(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 65536:
                return {}
            try:
                obj = json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}
            return obj if isinstance(obj, dict) else {}

        def _locked_out(self) -> None:
            body = (STATIC_DIR / "locked.html").read_bytes() if (STATIC_DIR / "locked.html").exists() else b"Locked"
            self._send(403, body, "text/html; charset=utf-8", {"Cache-Control": "no-store"})

        # ---------------- routes

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def do_GET(self) -> None:  # noqa: N802
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            path = u.path
            if path.startswith("/static/") or path.startswith("/fonts/") or path in ("/favicon.ico", "/manifest.json"):
                self._static(path)
                return
            if not self._authed(qs):
                if path.startswith("/api/") or path.startswith("/photo/") or path.startswith("/thumb/"):
                    self._json({"error": "locked"}, 403)
                else:
                    self._locked_out()
                return
            gallery.note_client(self.client_address[0])

            if "k" in qs and path == "/":
                # swap the link token for a cookie and drop it from the address bar
                self.send_response(303)
                self.send_header("Location", "/")
                self.send_header("Set-Cookie", f"{COOKIE}={gallery.token}; Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == "/":
                self._file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            elif path == "/api/state":
                self._json(gallery.state_json())
            elif path == "/api/photos":
                photos = gallery.db.list_photos(limit=5000)
                self._json({"photos": [gallery.photo_json(p) for p in photos], "state": gallery.state_json()})
            elif path.startswith("/api/photo/"):
                rec = self._photo(path.rsplit("/", 1)[-1])
                self._json(gallery.photo_detail(rec)) if rec else self._json({"error": "not found"}, 404)
            elif path.startswith("/thumb/"):
                rec = self._photo(path.rsplit("/", 1)[-1])
                if rec is None:
                    self._json({"error": "not found"}, 404)
                else:
                    self._file(Path(rec.thumb_path), "image/jpeg", cache="private, max-age=31536000, immutable")
            elif path.startswith("/photo/"):
                self._photo_file(path, qs)
            elif path == "/api/preview.jpg":
                data = gallery.preview_jpeg()
                if data is None:
                    self._json({"error": "no preview"}, 404)
                else:
                    self._send(200, data, "image/jpeg", {"Cache-Control": "no-store"})
            elif path == "/zip":
                self._zip(qs)
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if not self._authed(qs):
                self._json({"error": "locked"}, 403)
                return
            gallery.note_client(self.client_address[0])
            body = self._read_json()
            parts = u.path.strip("/").split("/")
            if parts[:2] == ["api", "photo"] and len(parts) == 4:
                rec = self._photo(parts[2])
                if rec is None:
                    self._json({"error": "not found"}, 404)
                    return
                if parts[3] == "favorite":
                    fav = bool(body.get("fav", not rec.favorite))
                    gallery.db.set_favorite(rec.id, fav)
                    self._json({"ok": True, "fav": fav})
                    return
                if parts[3] == "delete":
                    if not gallery.allow_delete:
                        self._json({"error": "delete disabled"}, 403)
                        return
                    ok = gallery.storage_mgr.delete_photo_and_files(rec.id)
                    log.info("Phone gallery: deleted %s", rec.rel_path)
                    self._json({"ok": ok})
                    return
            if u.path == "/api/delete":
                if not gallery.allow_delete:
                    self._json({"error": "delete disabled"}, 403)
                    return
                ids = [int(i) for i in body.get("ids", []) if str(i).isdigit()][:500]
                n = sum(1 for i in ids if gallery.storage_mgr.delete_photo_and_files(i))
                log.info("Phone gallery: deleted %d photos", n)
                self._json({"ok": True, "deleted": n})
                return
            if u.path == "/api/favorite":
                ids = [int(i) for i in body.get("ids", []) if str(i).isdigit()][:500]
                fav = bool(body.get("fav", True))
                for i in ids:
                    gallery.db.set_favorite(i, fav)
                self._json({"ok": True})
                return
            if u.path == "/api/shutter":
                if not (gallery.remote_shutter and gallery.hooks.request_shutter):
                    self._json({"error": "remote shutter disabled"}, 403)
                    return
                gallery.hooks.request_shutter()
                gallery.shots_from_phone += 1
                self._json({"ok": True})
                return
            if u.path == "/api/retry-uploads":
                n = gallery.hooks.retry_uploads() if gallery.hooks.retry_uploads else 0
                self._json({"ok": True, "retried": n})
                return
            self._json({"error": "not found"}, 404)

        # ---------------- bodies

        def _static(self, path: str) -> None:
            if path.startswith("/fonts/"):
                name = path[len("/fonts/"):]
                for cand in _FONT_FILES.get(name, ()):
                    if Path(cand).exists():
                        ctype = "font/otf" if cand.endswith(".otf") else "font/ttf"
                        self._file(Path(cand), ctype, cache="public, max-age=31536000, immutable")
                        return
                self._json({"error": "not found"}, 404)
                return
            name = "favicon.svg" if path == "/favicon.ico" else path.rsplit("/", 1)[-1]
            target = (STATIC_DIR / name).resolve()
            if target.parent != STATIC_DIR.resolve() or not target.is_file():
                self._json({"error": "not found"}, 404)
                return
            ctype = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                     ".svg": "image/svg+xml", ".json": "application/manifest+json"}.get(target.suffix)
            self._file(target, ctype, cache="no-cache")

        def _photo_file(self, path: str, qs: dict[str, list[str]]) -> None:
            parts = path.strip("/").split("/")  # photo/<id>[/orig|/raw]
            rec = self._photo(parts[1]) if len(parts) >= 2 else None
            if rec is None:
                self._json({"error": "not found"}, 404)
                return
            variant = parts[2] if len(parts) >= 3 else "final"
            stem = rec.filename[:-4] if rec.filename.endswith(".jpg") else rec.filename
            if variant == "orig" and rec.orig_path:
                target, name = Path(rec.orig_path), f"{stem}_orig.jpg"
            elif variant == "raw" and rec.abs_path.endswith(".jpg"):
                target, name = Path(rec.abs_path[:-4] + "_unfiltered.jpg"), f"{stem}_unfiltered.jpg"
            else:
                target, name = Path(rec.abs_path), rec.filename
            dl = qs.get("dl", ["0"])[0] == "1"
            day = rec.rel_path.split("/")[0]
            self._file(target, "image/jpeg", cache="private, max-age=600",
                       download_name=f"{day}_{name}" if dl else None)

        def _zip(self, qs: dict[str, list[str]]) -> None:
            ids = [int(i) for i in ",".join(qs.get("ids", [""])).split(",") if i.isdigit()][:500]
            recs = [r for r in (gallery.db.get_photo(i) for i in ids) if r is not None]
            if not recs:
                self._json({"error": "nothing selected"}, 400)
                return
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:  # JPEGs don't compress further
                for r in recs:
                    p = Path(r.abs_path)
                    if p.exists():
                        zf.write(p, f"{r.rel_path.split('/')[0]}_{r.filename}")
            stamp = time.strftime("%Y%m%d_%H%M")
            self._send(200, buf.getvalue(), "application/zip",
                       {"Content-Disposition": f'attachment; filename="RetroCam_{stamp}_{len(recs)}photos.zip"',
                        "Cache-Control": "no-store"})

    return Handler
