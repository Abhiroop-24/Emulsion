"""Draw an orientation test pattern straight into an fbtft framebuffer (RGB565).

Usage on the Pi:  python3 tools/spi_test_pattern.py [/dev/fb0]
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import numpy as np  # noqa: E402
import pygame  # noqa: E402


def fb_geometry(dev: str) -> tuple[int, int, int, int]:
    name = Path(dev).name
    sysfs = Path("/sys/class/graphics") / name
    w, h = (int(v) for v in (sysfs / "virtual_size").read_text().strip().split(","))
    bpp = int((sysfs / "bits_per_pixel").read_text())
    stride = int((sysfs / "stride").read_text())
    return w, h, bpp, stride


def main() -> int:
    dev = sys.argv[1] if len(sys.argv) > 1 else "/dev/fb0"
    w, h, bpp, stride = fb_geometry(dev)
    print(f"{dev}: {w}x{h} {bpp}bpp stride={stride}")
    pygame.init()
    surf = pygame.Surface((w, h))
    surf.fill((0, 0, 0))
    bars = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
            (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0)]
    bw = w // len(bars)
    for i, c in enumerate(bars):
        pygame.draw.rect(surf, c, (i * bw, h // 3, bw, h // 3))
    for x in range(0, w, 40):
        pygame.draw.line(surf, (60, 60, 60), (x, 0), (x, h // 3))
    pygame.draw.rect(surf, (255, 255, 255), (0, 0, w, h), 2)
    font = pygame.font.Font(None, 34)
    small = pygame.font.Font(None, 24)
    t = font.render("TOP", True, (255, 255, 255))
    surf.blit(t, ((w - t.get_width()) // 2, 8))
    surf.blit(small.render("LEFT", True, (255, 255, 255)), (8, h // 2 - 70))
    r = small.render("RIGHT", True, (255, 255, 255))
    surf.blit(r, (w - r.get_width() - 8, h // 2 - 70))
    msg = small.render("USB/Ethernet ports should be on this side  -->", True, (255, 255, 0))
    surf.blit(msg, (w - msg.get_width() - 10, h - 60))
    info = small.render(f"{w}x{h}  {bpp}bpp  R G B bars", True, (200, 200, 200))
    surf.blit(info, (10, h - 28))
    rgb = np.transpose(pygame.surfarray.array3d(surf), (1, 0, 2)).astype(np.uint16)
    px = ((rgb[..., 0] & 0xF8) << 8) | ((rgb[..., 1] & 0xFC) << 3) | (rgb[..., 2] >> 3)
    data = px.astype("<u2")
    if stride != w * 2:
        padded = np.zeros((h, stride // 2), dtype="<u2")
        padded[:, :w] = data
        data = padded
    with open(dev, "r+b", buffering=0) as fh:
        fh.write(data.tobytes())
    print("pattern written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
