"""Phone gallery: QR encoder, token lock, photo API, favourites, zip, delete, remote shutter."""

from __future__ import annotations

import io
import json
from pathlib import Path
import urllib.error
import urllib.request
import zipfile

import numpy as np
from PIL import Image
import pytest

from retrocam.storage import StorageDB, StorageManager
from retrocam.web.qr import encode
from retrocam.web.server import PhoneGallery, PhoneHooks


# ------------------------------------------------------------------ QR


def test_qr_sizes_and_function_patterns() -> None:
    m = encode("http://192.168.1.12:8080/?k=abcdefghijkl")
    assert len(m) == 29 and all(len(r) == 29 for r in m)  # version 3
    # finder pattern corners: dark ring, light gap, dark 3x3 core
    for cx, cy in ((3, 3), (25, 3), (3, 25)):
        assert m[cy][cx] and m[cy - 3][cx - 3] and not m[cy - 2][cx - 2]
    assert len(encode("x" * 180)) == 53  # version 9
    with pytest.raises(ValueError):
        encode("x" * 400)


def test_qr_decodes_with_opencv() -> None:
    cv2 = pytest.importorskip("cv2")
    for text in ("http://172.26.56.247:8080/?k=Ab3dEf9h-_xY", "hi", "http://10.0.0.5:8080/?k=" + "z" * 60):
        a = np.array(encode(text), dtype=np.uint8)
        img = np.pad((1 - a) * 255, 4, constant_values=255).astype(np.uint8)
        img = cv2.resize(img, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
        assert cv2.QRCodeDetector().detectAndDecode(img)[0] == text


# ------------------------------------------------------------------ server


def _jpeg(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (64, 48)) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, "JPEG")
    return path.stat().st_size


@pytest.fixture()
def gallery(tmp_path: Path):
    db = StorageDB(tmp_path / "r.db")
    dcim, thumbs = tmp_path / "DCIM", tmp_path / "thumbs"
    mgr = StorageManager(db, dcim, thumbs)
    for i in range(3):
        stem = f"IMG_000{i + 1}"
        jpg = dcim / "20261216" / f"{stem}.jpg"
        size = _jpeg(jpg, (40 * i, 80, 120))
        _jpeg(dcim / "20261216" / f"{stem}_orig.jpg", (90, 90, 90))
        _jpeg(thumbs / f"20261216_{stem}_thumb.jpg", (10, 10, 10), (32, 32))
        side = dcim / "20261216" / f"{stem}.json"
        side.write_text(json.dumps({"camera": {"exposure_us": 33333, "iso": 200, "analogue_gain": 2.0, "lux": 120.5},
                                    "settings": {"look_strength": 0.8}, "render": {"shutter_to_saved_sec": 2.9}}))
        db.insert_photo(
            filename=f"{stem}.jpg", rel_path=f"20261216/{stem}.jpg", abs_path=str(jpg),
            thumb_path=str(thumbs / f"20261216_{stem}_thumb.jpg"), dng_path=None,
            orig_path=str(dcim / "20261216" / f"{stem}_orig.jpg"), sidecar_path=str(side),
            captured_at=f"2026-12-16T10:5{i}:00", clock_unsynced=False, width=64, height=48, size_bytes=size,
            sha256="0" * 64, look_id="instant600" if i else "none", look_strength=0.8, scene_mode="auto", iso=200,
            shutter_us=33333, ev=0.0, wb_label="auto", zoom=1.0, enqueue_upload=False,
        )
    shots: list[int] = []
    frame = np.full((48, 64, 3), 200, dtype=np.uint8)
    g = PhoneGallery(
        db, mgr, tmp_path,
        PhoneHooks(request_shutter=lambda: shots.append(1), preview_rgb=lambda: frame,
                   look_label=lambda lid: "No look" if lid == "none" else "Instant 600"),
        port=0, host="127.0.0.1",
    )
    assert g.start()
    g.shots = shots  # type: ignore[attr-defined]
    try:
        yield g
    finally:
        g.stop()
        db.close()


def _req(g: PhoneGallery, path: str, *, cookie: bool = True, data: dict | None = None):
    req = urllib.request.Request(f"http://127.0.0.1:{g.port}{path}",
                                 data=json.dumps(data).encode() if data is not None else None,
                                 method="POST" if data is not None else "GET")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if cookie:
        req.add_header("Cookie", f"rc_k={g.token}")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def test_locked_without_token_and_link_sets_cookie(gallery: PhoneGallery) -> None:
    assert _req(gallery, "/", cookie=False)[0] == 403
    assert _req(gallery, "/api/photos", cookie=False)[0] == 403
    assert _req(gallery, "/photo/1", cookie=False)[0] == 403

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):  # noqa: ANN002, ANN003
            return None

    opener = urllib.request.build_opener(NoRedirect)
    try:
        opener.open(f"http://127.0.0.1:{gallery.port}/?k={gallery.token}", timeout=5)
        raise AssertionError("expected a redirect")
    except urllib.error.HTTPError as e:
        assert e.code == 303 and e.headers["Location"] == "/"
        assert f"rc_k={gallery.token}" in e.headers["Set-Cookie"] and "HttpOnly" in e.headers["Set-Cookie"]
    assert _req(gallery, "/")[0] == 200
    # static assets load without the key (the locked page needs them)
    assert _req(gallery, "/static/app.css", cookie=False)[0] == 200
    assert _req(gallery, "/static/../server.py", cookie=False)[0] == 404


def test_photo_list_detail_and_files(gallery: PhoneGallery) -> None:
    code, _, body = _req(gallery, "/api/photos")
    data = json.loads(body)
    assert code == 200 and len(data["photos"]) == 3 and data["state"]["photos"] == 3
    p = data["photos"][0]
    assert p["name"] == "IMG_0003.jpg" and p["day"] == "20261216" and p["hasOrig"] and not p["fav"]
    assert {x["lookLabel"] for x in data["photos"]} == {"No look", "Instant 600"}
    d = json.loads(_req(gallery, f"/api/photo/{p['id']}")[2])
    assert d["exposureUs"] == 33333 and d["lux"] == 120.5 and d["savedSec"] == 2.9
    code, hdr, img = _req(gallery, f"/photo/{p['id']}?dl=1")
    assert code == 200 and img[:2] == b"\xff\xd8" and "IMG_0003.jpg" in hdr["Content-Disposition"]
    assert _req(gallery, f"/photo/{p['id']}/orig")[0] == 200
    assert _req(gallery, f"/thumb/{p['id']}")[2][:2] == b"\xff\xd8"


def test_favourites_zip_delete_and_shutter(gallery: PhoneGallery) -> None:
    ids = [p["id"] for p in json.loads(_req(gallery, "/api/photos")[2])["photos"]]
    v0 = json.loads(_req(gallery, "/api/state")[2])["version"]
    assert json.loads(_req(gallery, f"/api/photo/{ids[0]}/favorite", data={"fav": True})[2])["fav"] is True
    assert gallery.db.get_photo(ids[0]).favorite
    assert json.loads(_req(gallery, "/api/state")[2])["version"] != v0  # phones notice the change
    _req(gallery, "/api/favorite", data={"ids": ids, "fav": False})
    assert not any(gallery.db.get_photo(i).favorite for i in ids)

    code, hdr, z = _req(gallery, f"/zip?ids={ids[0]},{ids[1]}")
    assert code == 200 and hdr["Content-Type"] == "application/zip"
    assert sorted(zipfile.ZipFile(io.BytesIO(z)).namelist()) == ["20261216_IMG_0002.jpg", "20261216_IMG_0003.jpg"]

    rec = gallery.db.get_photo(ids[0])
    assert json.loads(_req(gallery, f"/api/photo/{ids[0]}/delete", data={})[2])["ok"]
    assert gallery.db.get_photo(ids[0]) is None and not Path(rec.abs_path).exists()
    assert json.loads(_req(gallery, "/api/delete", data={"ids": ids[1:]})[2])["deleted"] == 2
    assert gallery.db.count_photos() == 0

    assert _req(gallery, "/api/shutter", data={})[0] == 200 and gallery.shots == [1]  # type: ignore[attr-defined]
    code, _, jpg = _req(gallery, "/api/preview.jpg")
    assert code == 200 and jpg[:2] == b"\xff\xd8"
    assert gallery.active_clients() == 1


def test_new_link_signs_phones_out(gallery: PhoneGallery, tmp_path: Path) -> None:
    old = gallery.token
    assert (tmp_path / "phone_gallery_token").read_text() == old
    new = gallery.rotate_token()
    assert new != old and (tmp_path / "phone_gallery_token").read_text() == new
    req = urllib.request.Request(f"http://127.0.0.1:{gallery.port}/api/state", headers={"Cookie": f"rc_k={old}"})
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(req, timeout=5)
    assert ei.value.code == 403
    assert _req(gallery, "/api/state")[0] == 200  # _req uses the current token
    assert gallery.url("10.0.0.9") == f"http://10.0.0.9:{gallery.port}/?k={new}"


def test_delete_can_be_turned_off(gallery: PhoneGallery) -> None:
    gallery.allow_delete = False
    pid = json.loads(_req(gallery, "/api/photos")[2])["photos"][0]["id"]
    assert _req(gallery, f"/api/photo/{pid}/delete", data={})[0] == 403
    assert gallery.db.get_photo(pid) is not None
