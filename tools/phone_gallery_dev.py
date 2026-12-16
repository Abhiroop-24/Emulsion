"""Run the phone gallery on a laptop against a copy of the camera's photos.

    # on the Pi: copy the DB, DCIM and thumbnails into a folder
    python tools/phone_gallery_dev.py --data <folder with rc_dev.db, DCIM/, .local/share/retrocam/thumbs/>

Paths stored in the DB (/home/abhiroop/...) are rewritten into a working copy of the DB.
Remote shutter and live preview are faked: the preview cycles through the photos.
"""

from __future__ import annotations

import argparse
import itertools
import logging
from pathlib import Path
import shutil
import sqlite3
import sys
import time

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from retrocam.storage import StorageDB, StorageManager  # noqa: E402
from retrocam.web.server import PhoneGallery, PhoneHooks  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--home", default="/home/abhiroop")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    data = args.data.resolve()
    work = data / "work.db"
    shutil.copyfile(data / "rc_dev.db", work)
    con = sqlite3.connect(work)
    home = data.as_posix()
    for col in ("abs_path", "thumb_path", "orig_path", "sidecar_path", "dng_path"):
        con.execute(f"UPDATE photos SET {col}=replace({col}, ?, ?) WHERE {col} IS NOT NULL", (args.home, home))
    con.commit()
    con.close()

    db = StorageDB(work)
    mgr = StorageManager(db, data / "DCIM", data / ".local/share/retrocam/thumbs")
    frames = itertools.cycle([p for p in sorted((data / "DCIM").rglob("*_orig.jpg"))] or [None])
    state = {"shots": 0, "last": 0.0, "frame": None}

    def preview() -> np.ndarray | None:
        if time.monotonic() - state["last"] > 2.0 or state["frame"] is None:
            p = next(frames)
            if p is None:
                return None
            im = Image.open(p).convert("RGB")
            im = im.resize((640, int(im.height * 640 / im.width)))
            state["frame"], state["last"] = np.asarray(im), time.monotonic()
        return state["frame"]

    def shutter() -> None:
        state["shots"] += 1
        logging.info("fake shutter %d", state["shots"])

    gallery = PhoneGallery(
        db, mgr, data,
        PhoneHooks(
            request_shutter=shutter,
            preview_rgb=preview,
            camera_status=lambda: {"lookLabel": "Instant 600", "tempC": 41.2, "wifi": "Airtel_Kotian", "offline": False,
                                   "developing": 0, "version": "0.1.0", "syncEnabled": True, "flash": "auto"},
            look_label=lambda lid: lid.replace("_", " ").title(),
            on_new_client=lambda ip: logging.info("new phone %s", ip),
            retry_uploads=lambda: 0,
        ),
        port=args.port, host="127.0.0.1",
    )
    gallery.start()
    print("open", gallery.url("127.0.0.1"), flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        gallery.stop()


if __name__ == "__main__":
    main()
