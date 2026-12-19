"""Save what is on the SPI panel right now: reads the fbtft framebuffer (RGB565) to a PNG.

    python3 tools/spi_screenshot.py out.png [/dev/fb0]
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "spi_screen.png")
    dev = Path(sys.argv[2] if len(sys.argv) > 2 else "/dev/fb0")
    sysfs = Path("/sys/class/graphics") / dev.name
    w, h = (int(v) for v in (sysfs / "virtual_size").read_text().strip().split(","))
    stride = int((sysfs / "stride").read_text())
    raw = np.frombuffer(dev.read_bytes()[: stride * h], dtype="<u2").reshape(h, stride // 2)[:, :w]
    r = ((raw >> 11) & 0x1F).astype(np.uint16)
    g = ((raw >> 5) & 0x3F).astype(np.uint16)
    b = (raw & 0x1F).astype(np.uint16)
    rgb = np.dstack([(r * 527 + 23) >> 6, (g * 259 + 33) >> 6, (b * 527 + 23) >> 6]).astype(np.uint8)
    Image.fromarray(rgb, "RGB").save(out)
    print(f"{out}: {w}x{h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
