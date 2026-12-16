from datetime import datetime
from pathlib import Path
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


REQUESTED_LABELS = (
    "Px-680", "Px-680 Warm", "Px-680 Cold", "Px-70", "Px-70 Warm", "Px-70 Cold", "Time Zero Expired",
    "669", "690", "Fp-100c", "Polachrome", "B&W 665", "B&W 664", "B&W 667", "B&W 672", "Fp-3000b",
    "Expired Polaroid", "Faded Analog", "Pink Fade", "Tri-X 400", "T-Max 400", "Faux Infrared",
    "Digicam 2003", "Disposable Flash", "Y2K Compact",
)


def test_all_presets_load_requested_labels_and_frame_ratios() -> None:
    cfg = load_config(REPO_ROOT / "config")
    presets = cfg.presets.presets
    labels = [presets[i].label for i in cfg.presets.ordered_ids]
    for want in REQUESTED_LABELS:
        assert want in labels, f"missing preset {want}"
    assert len(set(labels)) == len(labels)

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
        assert out.shape == (480, 640, 3)
        assert dt_ms < 35.0, f"{pid} preview took {dt_ms:.2f}ms"


def _identity_hald(level: int) -> Image.Image:
    n = level * level
    c = np.round(np.linspace(0, 255, n)).astype(np.uint8)
    b, g, r = np.meshgrid(c, c, c, indexing="ij")
    return Image.fromarray(np.stack([r, g, b], -1).reshape(level ** 3, level ** 3, 3))


def test_hald_png_loads_with_correct_axis_order(tmp_path: Path) -> None:
    from retrocam.looks.lut import load_hald_lut

    # Identity Hald (level 8 -> 64^3, resampled to 33^3) must leave an image unchanged
    p = tmp_path / "ident.png"
    _identity_hald(8).save(p)
    lut = load_hald_lut(p)
    assert lut.size == 33
    arr = np.random.default_rng(2).integers(0, 256, (40, 40, 3), dtype=np.uint8)
    out = apply_lut_trilinear_reference(arr, lut)
    assert int(np.abs(out.astype(int) - arr.astype(int)).max()) <= 2

    # A red<->blue swapping Hald must swap channels (catches transposed axes)
    swap = np.asarray(_identity_hald(4))[..., ::-1]
    p2 = tmp_path / "swap.png"
    Image.fromarray(np.ascontiguousarray(swap)).save(p2)
    out2 = apply_lut_trilinear_reference(np.array([[[250, 10, 60]]], dtype=np.uint8), load_hald_lut(p2))
    assert abs(int(out2[0, 0, 0]) - 60) <= 3 and abs(int(out2[0, 0, 2]) - 250) <= 3


def test_user_luts_folder_wins_and_optional_lut_falls_back(tmp_path: Path, monkeypatch) -> None:
    import retrocam.looks.lut as lutmod
    from retrocam.looks.registry import preset_lut

    monkeypatch.setattr(lutmod, "USER_LUTS_DIR", tmp_path)
    presets = load_config(REPO_ROOT / "config").presets.presets
    # Nothing fetched: Expired Polaroid uses its bundled fallback, Faux Infrared the builtin
    assert preset_lut(presets["expired_instant"]).title == load_cube_lut(LUTS_DIR / "polaroid_time_zero_expired.cube").title
    assert preset_lut(presets["faux_infrared"]).title == "builtin:faux_ir"
    assert preset_lut(presets["pink_fade"]) is None
    # A fetched .png in ./luts is used, even though nothing is bundled under that name
    _identity_hald(4).save(tmp_path / "pink_fade.png")
    assert preset_lut(presets["pink_fade"]).size == 16


def test_frame_cards_match_physical_sizes() -> None:
    from retrocam.looks.frames import apply_procedural_frame

    img = Image.fromarray(make_fixture_scene(1600, 1200))
    dt = datetime(2026, 12, 15, 12, 0, 0)
    for style, card in (("square_classic", (88, 107)), ("mini_portrait", (54, 86)), ("wide_landscape", (108, 86))):
        out = apply_procedural_frame(img, style, "white", dt, caption_text=None, rng=np.random.default_rng(1))
        assert abs(out.size[0] / out.size[1] - card[0] / card[1]) < 0.02, (style, out.size)


def test_every_preset_renders(tmp_path: Path) -> None:
    cfg = load_config(REPO_ROOT / "config")
    img = Image.fromarray(make_fixture_scene(240, 180))
    dt = datetime(2026, 12, 15, 12, 0, 0)
    for pid in cfg.presets.ordered_ids:
        out = apply_preset_pipeline(img, cfg.presets.presets[pid], 1.0, dt, False, seed=3, luts_dir=LUTS_DIR)
        assert out.mode == "RGB" and min(out.size) > 100, pid
