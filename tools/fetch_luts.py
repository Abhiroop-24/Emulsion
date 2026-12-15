"""Download verified CC BY-SA 4.0 13x13x13 .cube LUTs from G'MIC Color Presets."""

from __future__ import annotations

import io
from pathlib import Path
import urllib.parse
import urllib.request
import zipfile

GMIC_BASE = "https://gmic.eu/color_presets"

# Map: local_filename -> (gmic_pack_dir, remote_base_name)
CLEARED_LUTS: dict[str, tuple[str, str]] = {
    # A. Instant Colour (Pat David / RawTherapee Collection, CC BY-SA 4.0)
    "polaroid_px-680.cube": ("instant_consumer", "polaroid_px-680"),
    "polaroid_px-680_warm.cube": ("instant_consumer", "polaroid_px-680_warm"),
    "polaroid_px-680_cold.cube": ("instant_consumer", "polaroid_px-680_cold"),
    "polaroid_px-70.cube": ("instant_consumer", "polaroid_px-70"),
    "polaroid_px-70_warm.cube": ("instant_consumer", "polaroid_px-70_warm"),
    "polaroid_px-70_cold.cube": ("instant_consumer", "polaroid_px-70_cold"),
    "polaroid_time_zero_expired.cube": ("instant_consumer", "polaroid_time_zero_expired"),
    "polaroid_time_zero_expired_cold.cube": ("instant_consumer", "polaroid_time_zero_expired_cold"),
    "polaroid_px-100uv+_warm.cube": ("instant_consumer", "polaroid_px-100uv+_warm"),
    "polaroid_px-100uv+_cold.cube": ("instant_consumer", "polaroid_px-100uv+_cold"),
    "polaroid_669.cube": ("instant_pro", "polaroid_669"),
    "polaroid_690.cube": ("instant_pro", "polaroid_690"),
    "fuji_fp-100c.cube": ("instant_pro", "fuji_fp-100c"),
    "fuji_fp-100c_negative.cube": ("instant_pro", "fuji_fp-100c_negative"),
    "polaroid_polachrome.cube": ("colorslide", "polaroid_polachrome"),
    # B. Instant B&W (Pat David / RawTherapee Collection, CC BY-SA 4.0)
    "polaroid_665.cube": ("instant_pro", "polaroid_665"),
    "polaroid_664.cube": ("bw", "polaroid_664"),
    "polaroid_667.cube": ("bw", "polaroid_667"),
    "polaroid_672.cube": ("bw", "polaroid_672"),
    "fuji_fp-3000b_hc.cube": ("instant_pro", "fuji_fp-3000b_hc"),
    # C. Expired / Faded extras (Pat David, CC BY-SA 4.0)
    "agfa_vista_200.cube": ("negative_color", "agfa_vista_200"),
    "agfa_ultra_color_100.cube": ("negative_color", "agfa_ultra_color_100"),
    "fuji_astia_100f.cube": ("colorslide", "fuji_astia_100f"),
    # D. 35mm / B&W & Colour Film (Pat David, CC BY-SA 4.0)
    "kodak_tri-x_400.cube": ("bw", "kodak_tri-x_400"),
    "kodak_t-max_400.cube": ("bw", "kodak_t-max_400"),
    "rollei_ortho_25.cube": ("bw", "rollei_ortho_25"),
    "rollei_ir_400.cube": ("bw", "rollei_ir_400"),
    "kodak_portra_400_vc.cube": ("negative_old", "kodak_portra_400_vc"),
    "fuji_velvia_50.cube": ("colorslide", "fuji_velvia_50"),
}


def main() -> None:
    out_dir = Path(__file__).resolve().parents[1] / "assets" / "luts"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Remove legacy M4 placeholder cubes no longer referenced directly
    for old_name in ("tri_x.cube", "bw_high.cube", "polaroid_600.cube", "polaroid_exp.cube", "faded_film.cube"):
        old_p = out_dir / old_name
        if old_p.exists():
            old_p.unlink()

    for local_name, (pack, base) in CLEARED_LUTS.items():
        dst = out_dir / local_name
        quoted = urllib.parse.quote(f"{base}.zip", safe="_-+.")
        url = f"{GMIC_BASE}/{pack}/clut/{quoted}"
        req = urllib.request.Request(url, headers={"User-Agent": "RetroCam-LUT-Fetcher/1.0"})
        data = urllib.request.urlopen(req, timeout=20).read()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            cubes = [n for n in zf.namelist() if n.lower().endswith(".cube")]
            if not cubes:
                raise RuntimeError(f"No .cube in {url}: {zf.namelist()}")
            cube_bytes = zf.read(cubes[0])
        dst.write_bytes(cube_bytes)
        print(f"OK {local_name:36s} <- {pack}/{base}.zip ({len(cube_bytes)} B)")


if __name__ == "__main__":
    main()
