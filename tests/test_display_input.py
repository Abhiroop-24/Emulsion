from pathlib import Path
import numpy as np
import pygame

from retrocam.display import HeadlessDisplayBackend, SpiFramebufferStub, surface_to_rgb565_bytes
from retrocam.input import FakeInputSource, InputEvent


def test_spi_rgb565_conversion_dimensions_and_colors() -> None:
    pygame.init()
    try:
        surf = pygame.Surface((640, 480))
        surf.fill((255, 0, 0))  # Pure red -> RGB565 0xF800
        payload = surface_to_rgb565_bytes(surf, (320, 240))
        assert len(payload) == 320 * 240 * 2
        arr = np.frombuffer(payload, dtype="<u2")
        assert int(arr[0]) == 0xF800

        stub = SpiFramebufferStub(fb_path=Path("/dev/nonexistent_fb_test"))
        stub.start()
        stub.present(surf)
        stub.stop()
        assert stub.frames_written == 1
    finally:
        pygame.quit()


def test_headless_backend_writes_640_and_320_pngs(tmp_path: Path) -> None:
    backend = HeadlessDisplayBackend(output_dir=tmp_path)
    backend.start()
    try:
        canvas = backend.create_canvas()
        canvas.fill((40, 40, 40))
        backend.present(canvas)
        p640 = tmp_path / "frame_0001_640x480.png"
        p320 = tmp_path / "frame_0001_320x240.png"
        assert p640.exists() and p640.stat().st_size > 200
        assert p320.exists() and p320.stat().st_size > 100
    finally:
        backend.stop()


def test_fake_input_source_fifo() -> None:
    src = FakeInputSource([InputEvent(kind="click", timestamp_ns=100, pos=(120, 200), button=1)])
    src.push(InputEvent(kind="key", timestamp_ns=200, key="space"))
    evs = src.poll()
    assert [e.kind for e in evs] == ["click", "key"]
    assert src.poll() == []
