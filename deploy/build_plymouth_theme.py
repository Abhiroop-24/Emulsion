"""Generate monochrome RetroCam Plymouth splash PNG and theme files."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def build_plymouth_assets(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    w, h = 640, 480
    img = Image.new("RGB", (w, h), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    cx, cy = w // 2, h // 2 - 22
    # Minimalist camera aperture mark in pure white
    draw.ellipse((cx - 46, cy - 46, cx + 46, cy + 46), outline=(255, 255, 255), width=3)
    draw.ellipse((cx - 18, cy - 18, cx + 18, cy + 18), outline=(255, 255, 255), width=2)
    draw.rectangle((cx + 26, cy - 34, cx + 34, cy - 26), fill=(255, 255, 255))

    font_path = Path("/usr/share/fonts/opentype/inter/Inter-Bold.otf")
    font_sub_path = Path("/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf")
    f_main = ImageFont.truetype(str(font_path), 28) if font_path.exists() else ImageFont.load_default()
    f_sub = ImageFont.truetype(str(font_sub_path), 13) if font_sub_path.exists() else ImageFont.load_default()

    title = "RETROCAM"
    tb = draw.textbbox((0, 0), title, font=f_main)
    draw.text(((w - (tb[2] - tb[0])) // 2, cy + 68), title, fill=(255, 255, 255), font=f_main)

    sub = "OV5647  •  4:3  DIGITAL"
    sb = draw.textbbox((0, 0), sub, font=f_sub)
    draw.text(((w - (sb[2] - sb[0])) // 2, cy + 106), sub, fill=(160, 160, 160), font=f_sub)

    img.save(out_dir / "splash.png", format="PNG")

    (out_dir / "retrocam.plymouth").write_text(
        "[Plymouth Theme]\n"
        "Name=RetroCam\n"
        "Description=Minimalist monochrome RetroCam splash\n"
        "ModuleName=script\n\n"
        "[script]\n"
        f"ImageDir={out_dir}\n"
        f"ScriptFile={out_dir / 'retrocam.script'}\n",
        encoding="utf-8",
    )

    (out_dir / "retrocam.script").write_text(
        'Window.SetBackgroundTopColor(0, 0, 0);\n'
        'Window.SetBackgroundBottomColor(0, 0, 0);\n'
        'screen_w = Window.GetWidth();\n'
        'screen_h = Window.GetHeight();\n'
        'img = Image("splash.png");\n'
        'sp = Sprite(img);\n'
        'sp.SetPosition((screen_w - img.GetWidth()) / 2, (screen_h - img.GetHeight()) / 2, 10);\n',
        encoding="utf-8",
    )


if __name__ == "__main__":
    build_plymouth_assets(Path("/usr/share/plymouth/themes/retrocam"))
    print("Built RetroCam Plymouth theme")
