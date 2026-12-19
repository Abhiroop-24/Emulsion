"""SPI panel backend, touch calibration/mapping and the 480x320 layouts (no hardware needed)."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pygame
import pytest

from retrocam.config import load_config
from retrocam.config.schema import ConfigValidationError, _parse_spi_settings
from retrocam.display.spi_fb_backend import FbInfo, SpiFramebufferBackend
from retrocam.input.evdev_touch import EvdevTouchSource
from retrocam.input.touch_calibration import (
    apply_affine,
    calibration_targets,
    errors_px,
    fit_affine,
    verification_targets,
)

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"


@pytest.fixture()
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.font.init()
    pygame.display.set_mode((480, 320))
    yield
    pygame.quit()


def _fake_backend(tmp_path: Path) -> tuple[SpiFramebufferBackend, Path]:
    """Backend writing into a plain file laid out like a 480x320 RGB565 framebuffer."""
    fb = tmp_path / "fb"
    fb.write_bytes(bytes(960 * 320))
    b = SpiFramebufferBackend((480, 320))
    b.info = FbInfo(fb, "fb_test", 480, 320, 16, 960, (11, 5), (5, 6), (0, 5))
    b._conv = pygame.Surface((480, 320), 0, 16, b.info.masks)
    b._fd = os.open(fb, os.O_RDWR | getattr(os, "O_BINARY", 0))
    return b, fb


@pytest.mark.skipif(not hasattr(os, "pwrite"), reason="os.pwrite is POSIX-only (runs on the Pi)")
def test_rgb565_conversion_and_changed_rows_only(pg, tmp_path: Path) -> None:
    b, fb = _fake_backend(tmp_path)
    try:
        canvas = pygame.Surface((480, 320))
        canvas.fill((255, 0, 0))
        img = b.to_panel_pixels(canvas)
        assert img.shape == (320, 480) and int(img[0, 0]) == 0xF800
        b._write_changed(img)
        assert b.rows_written == 320
        pygame.draw.rect(canvas, (0, 0, 255), (10, 100, 20, 30))  # rows 100..129 change
        b._write_changed(b.to_panel_pixels(canvas))
        assert b.rows_written == 320 + 30
        b._write_changed(b.to_panel_pixels(canvas))  # nothing changed: nothing written
        assert b.skipped_frames == 1 and b.writes == 2
    finally:
        os.close(b._fd)
    data = np.frombuffer(fb.read_bytes(), dtype="<u2").reshape(320, 480)
    assert int(data[0, 0]) == 0xF800 and int(data[110, 15]) == 0x001F


def test_sw_rotate_180_flips(pg, tmp_path: Path) -> None:
    b, _fb = _fake_backend(tmp_path)
    b.sw_rotate = 180
    try:
        canvas = pygame.Surface((480, 320))
        canvas.fill((0, 0, 0))
        canvas.set_at((0, 0), (255, 255, 255))
        img = b.to_panel_pixels(canvas)
        assert int(img[319, 479]) == 0xFFFF and int(img[0, 0]) == 0
    finally:
        os.close(b._fd)


@pytest.mark.parametrize("swap,inv_x,inv_y", [(False, False, False), (True, False, True), (True, True, False)])
def test_affine_fit_handles_swapped_and_inverted_axes(swap: bool, inv_x: bool, inv_y: bool) -> None:
    rng = np.random.default_rng(1)

    def raw_of(sx: float, sy: float) -> tuple[float, float]:
        # a plausible ADS7846 mapping: ~ 3700 counts over the panel, offset ~ 200
        a, b = sx / 480.0, sy / 320.0
        if inv_x:
            a = 1 - a
        if inv_y:
            b = 1 - b
        rx, ry = 200 + 3700 * a, 250 + 3600 * b
        if swap:
            rx, ry = ry, rx
        return (rx + rng.normal(0, 4), ry + rng.normal(0, 4))

    tg = calibration_targets(480, 320)
    m = fit_affine([raw_of(*t) for t in tg], tg)
    vt = verification_targets(480, 320)
    err = errors_px(m, [raw_of(*t) for t in vt], vt)
    assert max(err) < 3.0


def test_touch_source_press_move_release() -> None:
    m = fit_affine([(0, 0), (4000, 0), (0, 4000)], [(0, 0), (480, 0), (0, 320)])
    src = EvdevTouchSource(m, (480, 320))

    class Reader:
        frames: list = []

        def read_frames(self):
            out, Reader.frames = Reader.frames, []
            return out

    src._reader = Reader()  # type: ignore[assignment]
    Reader.frames = [(2000, 2000, True), (2000, 2000, True)]  # press settles on the 2nd sample
    ev = src.poll()
    assert [e.kind for e in ev] == ["move", "click"] and ev[1].pos == (240, 160)
    Reader.frames = [(2100, 2000, True)]
    assert src.poll()[0].kind == "move"
    Reader.frames = [(2100, 2000, False)]
    ev = src.poll()
    assert ev[-1].kind == "move" and ev[-1].pos is None
    assert apply_affine(m, 4000, 4000) == pytest.approx((480, 320))


def test_spi_config_parsing() -> None:
    s = _parse_spi_settings({"touch_matrix": [0.1, 0, -5, 0, -0.08, 330], "sw_rotate": 180})
    assert s.touch_matrix[0] == pytest.approx(0.1) and s.sw_rotate == 180
    with pytest.raises(ConfigValidationError):
        _parse_spi_settings({"touch_matrix": [1, 2, 3]})
    with pytest.raises(ConfigValidationError):
        _parse_spi_settings({"sw_rotate": 45})
    cfg = load_config(CONFIG_DIR)
    assert cfg.app.display in ("hdmi", "spi", "both")
    assert (cfg.spi.width, cfg.spi.height) == (480, 320)


def test_compact_layout_renders_every_screen_with_big_targets(pg) -> None:
    from retrocam.system.monitor import SystemStats
    from retrocam.ui.screens_compact import CompactUiRenderer
    from retrocam.ui.state import AppScreen, UiState

    cfg = load_config(CONFIG_DIR)
    r = CompactUiRenderer(cfg)
    canvas = pygame.Surface((480, 320))
    frame = np.full((480, 640, 3), 90, dtype=np.uint8)
    for screen in AppScreen:
        st = UiState()
        st.screen = screen
        hits = r.render(canvas, state=st, live_frame=frame, histogram=None,
                        stats=SystemStats(clock_synced=True, disk_free_mb=10240), sync_summary={},
                        photos=[], latest_thumb_path=None, now_mono=0.0)
        for hb in hits:
            assert canvas.get_rect().contains(hb.rect), (screen, hb.action, hb.rect)
        if screen == AppScreen.LIVE:
            # the HDMI live layout: top chips + bottom deck, nothing tappable over the frame's middle
            assert {hb.action for hb in hits} >= {
                "shutter", "open_mode", "open_presets", "open_gallery", "open_quick", "open_settings",
                "open_manual_dial", "cycle_timer", "cycle_zoom", "toggle_theme"}
            assert all(hb.rect.height >= 40 for hb in hits)
            centre = pygame.Rect(110, 60, 260, 180)
            assert not any(hb.rect.colliderect(centre) for hb in hits)
