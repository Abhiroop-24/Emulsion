"""Build deterministic studio reference still-life image (320x240) for Preset Carousel previews."""

from __future__ import annotations

from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def build_preset_reference_image(w: int = 320, h: int = 240) -> Image.Image:
    """Create a rich, photographic gradient & portrait/landscape studio still-life card."""
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]

    # Golden-hour sky fading from rich cerulean blue to warm peach horizon -> deep forest foliage foreground
    horizon = 0.56
    sky_mask = np.clip((horizon - yy) / horizon, 0.0, 1.0)
    zero_xy = np.zeros((h, w), dtype=np.float32)
    r = zero_xy + np.where(yy < horizon, 42 + 195 * (1.0 - sky_mask) ** 1.3 + 28 * xx, 34 + 38 * (1.0 - yy) + 18 * np.sin(xx * 9.0))
    g = zero_xy + np.where(yy < horizon, 108 + 98 * (1.0 - sky_mask) ** 1.4, 82 + 44 * (1.0 - yy) + 14 * np.cos(xx * 11.0))
    b = zero_xy + np.where(yy < horizon, 210 - 65 * (1.0 - sky_mask) ** 1.6, 36 + 22 * (1.0 - yy))

    # Warm sunlight bloom near upper-right sun
    sun_r2 = (xx - 0.74) ** 2 + ((yy - 0.24) * 0.75) ** 2
    sun_glow = np.exp(-sun_r2 * 22.0)
    r += sun_glow * 95.0
    g += sun_glow * 78.0
    b += sun_glow * 42.0

    # Deep dark forest vignette foreground base & subtle shadow separation
    shadow_hill = np.clip((yy - 0.74 - 0.04 * np.sin(xx * 5.0)) * 6.0, 0.0, 1.0)
    r = r * (1.0 - 0.58 * shadow_hill) + 18.0 * shadow_hill
    g = g * (1.0 - 0.52 * shadow_hill) + 26.0 * shadow_hill
    b = b * (1.0 - 0.58 * shadow_hill) + 22.0 * shadow_hill

    arr = np.clip(np.stack([r, g, b], axis=-1), 0, 255).astype(np.uint8)
    img = Image.fromarray(arr).filter(ImageFilter.GaussianBlur(radius=1.2))
    draw = ImageDraw.Draw(img)

    # Warm terracotta portrait bust / flower accent on left-center for realistic skin/red/magenta tones
    draw.ellipse((62, 74, 152, 164), fill=(214, 138, 104))
    draw.ellipse((74, 82, 118, 126), fill=(242, 186, 152))
    # Bright crimson-coral accent blossom
    draw.ellipse((182, 134, 218, 168), fill=(214, 58, 52))
    draw.ellipse((190, 140, 208, 156), fill=(248, 128, 86))
    # Specular white orb highlight on right + dark silhouette pole on left to test shadow/highlight roll-off
    draw.ellipse((248, 126, 286, 164), fill=(244, 240, 232))
    draw.rectangle((16, 40, 32, 224), fill=(18, 16, 18))
    return img


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "assets" / "preset_ref.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    im = build_preset_reference_image(320, 240)
    im.save(out, format="JPEG", quality=92)
    print(f"Wrote {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
