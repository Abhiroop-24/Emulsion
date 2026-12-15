from datetime import datetime
from pathlib import Path
import time
import numpy as np
from PIL import Image

from retrocam.camera import make_fixture_scene
from retrocam.looks import (
    LOOK_CATALOGUE,
    apply_look_pipeline,
    apply_lut_pillow,
    apply_lut_trilinear_reference,
    apply_polaroid_frame,
    apply_preview_look,
    build_identity_lut,
    load_cube_lut,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
LUTS_DIR = REPO_ROOT / "assets" / "luts"


def test_pillow_lut_matches_reference_trilinear() -> None:
    rng = np.random.default_rng(7)
    arr = rng.integers(0, 256, (120, 160, 3), dtype=np.uint8)
    img = Image.fromarray(arr)

    for lut_path in [build_identity_lut(17), load_cube_lut(LUTS_DIR / "polaroid_600.cube")]:
        ref = apply_lut_trilinear_reference(arr, lut_path, strength=1.0)
        pil_out = np.asarray(apply_lut_pillow(img, lut_path, strength=1.0), dtype=np.uint8)
        diff = np.abs(ref.astype(np.int16) - pil_out.astype(np.int16))
        assert int(diff.max()) <= 3
        assert float(diff.mean()) < 0.8


def test_all_seven_looks_and_polaroid_ratio() -> None:
    arr = make_fixture_scene(320, 240)
    img = Image.fromarray(arr)
    dt = datetime(2026, 12, 15, 21, 15, 0)

    assert len(LOOK_CATALOGUE) == 7
    for look_id in LOOK_CATALOGUE:
        out = apply_look_pipeline(img, look_id, 1.0, dt, date_stamp=True, luts_dir=LUTS_DIR)
        assert out.mode == "RGB"
        if look_id in ("polaroid_600", "polaroid_exp"):
            # Must be 88:107 instant card portrait aspect ratio
            w, h = out.size
            ratio = w / h
            assert abs(ratio - (88.0 / 107.0)) < 0.03
        else:
            assert out.size == (320, 240)


def test_polaroid_frame_without_frame_option() -> None:
    img = Image.fromarray(make_fixture_scene(320, 240))
    dt = datetime(2026, 12, 15, 21, 15, 0)
    out = apply_look_pipeline(
        img, "polaroid_600", 1.0, dt, date_stamp=True, polaroid_frame=False, luts_dir=LUTS_DIR
    )
    assert out.size == (320, 240)


def test_live_preview_looks_fast() -> None:
    frame = make_fixture_scene(640, 480)
    for look_id in LOOK_CATALOGUE:
        # Warm cache once then measure steady-state per-frame time
        _ = apply_preview_look(frame, look_id, 1.0)
        t0 = time.perf_counter()
        out = apply_preview_look(frame, look_id, 1.0)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert out.shape == (480, 640, 3)
        assert dt_ms < 25.0, f"{look_id} took {dt_ms:.2f}ms"
