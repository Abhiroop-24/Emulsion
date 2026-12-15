from datetime import datetime
from pathlib import Path
import re
import time
import numpy as np
from PIL import Image

from retrocam.camera import make_fixture_scene
from retrocam.config import load_config
from retrocam.looks import (
    apply_look_pipeline,
    apply_lut_pillow,
    apply_lut_trilinear_reference,
    apply_preset_pipeline,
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

    for lut_obj in [
        build_identity_lut(13),
        load_cube_lut(LUTS_DIR / "polaroid_px-680_warm.cube"),
        load_cube_lut(LUTS_DIR / "fuji_velvia_50.cube"),
    ]:
        ref = apply_lut_trilinear_reference(arr, lut_obj, strength=1.0)
        pil_out = np.asarray(apply_lut_pillow(img, lut_obj, strength=1.0), dtype=np.uint8)
        diff = np.abs(ref.astype(np.int16) - pil_out.astype(np.int16))
        assert int(diff.max()) <= 3
        assert float(diff.mean()) < 0.8


def test_all_presets_load_neutral_labels_and_frame_ratios() -> None:
    cfg = load_config(REPO_ROOT / "config")
    presets = cfg.presets.presets
    assert len(presets) == 36  # Natural ('none') + 35 curated presets A..E

    forbidden_brands = ("polaroid", "kodak", "fuji", "agfa", "rollei", "tri-x", "t-max", "portra", "velvia")
    for pid, pdef in presets.items():
        low_ui = f"{pdef.label} {pdef.short_label}".lower()
        for brand in forbidden_brands:
            assert not re.search(rf"\b{re.escape(brand)}\b", low_ui), (
                f"Brand {brand} leaked into UI label of {pid}: {pdef.label}"
            )

    arr = make_fixture_scene(320, 240)
    img = Image.fromarray(arr)
    dt = datetime(2026, 12, 15, 22, 30, 0)

    # Check representative presets across all frame styles & procedural paths
    for pid, expected_ratio in (
        ("instant600_warm", 88.0 / 107.0),
        ("peel_classic", 54.0 / 86.0),
        ("pack_690", 108.0 / 86.0),
        ("classic_400", None),
        ("digicam_2003", 4.0 / 3.0),
        ("disposable_flash", 54.0 / 86.0),
        ("y2k_compact", 4.0 / 3.0),
    ):
        out = apply_preset_pipeline(img, presets[pid], 1.0, dt, date_stamp=True, seed=1234, luts_dir=LUTS_DIR)
        assert out.mode == "RGB"
        w, h = out.size
        if expected_ratio is not None:
            assert abs((w / h) - expected_ratio) < 0.04, f"{pid}: {w}x{h} vs ratio {expected_ratio}"
        elif pid == "classic_400":
            # 35mm sprocket adds top/bottom bands
            assert h > 240 and w == 320


def test_seeded_rendering_is_deterministic_and_frame_toggles_work() -> None:
    cfg = load_config(REPO_ROOT / "config")
    pdef = cfg.presets.presets["expired_instant"]
    img = Image.fromarray(make_fixture_scene(320, 240))
    dt = datetime(2026, 12, 15, 22, 30, 0)

    a = apply_preset_pipeline(img, pdef, 1.0, dt, True, seed=98765, luts_dir=LUTS_DIR)
    b = apply_preset_pipeline(img, pdef, 1.0, dt, True, seed=98765, luts_dir=LUTS_DIR)
    c = apply_preset_pipeline(img, pdef, 1.0, dt, True, seed=11111, luts_dir=LUTS_DIR)
    assert np.array_equal(np.asarray(a), np.asarray(b))
    assert not np.array_equal(np.asarray(a), np.asarray(c))

    no_frame = apply_preset_pipeline(img, pdef, 1.0, dt, True, seed=98765, frames_enabled=False, luts_dir=LUTS_DIR)
    assert no_frame.size == (320, 240)


def test_live_preview_presets_fast() -> None:
    cfg = load_config(REPO_ROOT / "config")
    frame = make_fixture_scene(640, 480)
    for pid in ("none", "instant600_warm", "peel_bw_665", "digicam_2003", "warm_portrait_400", "punchy_slide_50"):
        _ = apply_preview_look(frame, pid, 1.0, catalogue=cfg.presets, luts_dir=LUTS_DIR)
        t0 = time.perf_counter()
        out = apply_preview_look(frame, pid, 1.0, catalogue=cfg.presets, luts_dir=LUTS_DIR)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert out.ndim == 3 and out.shape[0] >= 120 and out.shape[1] >= 160
        assert dt_ms < 16.0, f"{pid} preview took {dt_ms:.2f}ms"
