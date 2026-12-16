"""List the G'MIC colour presets RetroCam can use but does not ship, and optionally fetch them.

These come from G'MIC's "Others" pack, which has no clear licence for
redistribution, so they are never committed. Fetch them yourself into ./luts
(gitignored); presets pick them up automatically and otherwise fall back to a
bundled or built-in LUT.

    python3 tools/gmic_presets.py            # list what to fetch, with URLs
    python3 tools/gmic_presets.py --fetch    # download into ./luts (HaldCLUT .png)
    python3 tools/gmic_presets.py --fetch --cube   # .cube (13^3) instead of .png (64^3)
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path
import sys
import urllib.request
import zipfile

GMIC_BASE = "https://gmic.eu/color_presets"
USER_LUTS = Path(__file__).resolve().parents[1] / "luts"

# (G'MIC pack, G'MIC preset name, RetroCam preset id, what happens without it)
WANTED: tuple[tuple[str, str, str, str], ...] = (
    ("others", "expired_polaroid", "expired_instant", "falls back to bundled Time Zero Expired LUT"),
    ("others", "faded_analog", "faded_analog", "falls back to bundled Agfa Vista 200 LUT"),
    ("others", "pink_fade", "pink_fade", "procedural tone/colour only"),
    ("others", "faux_infrared", "faux_infrared", "falls back to built-in faux IR channel mix"),
)


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "RetroCam-LUT-Fetcher/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def list_presets() -> None:
    print("G'MIC presets to fetch into", USER_LUTS)
    print("Licence: G'MIC 'Others' pack, no explicit redistribution licence -> personal use only, never commit.\n")
    for pack, name, pid, fallback in WANTED:
        have = [p.name for p in (USER_LUTS / f"{name}.png", USER_LUTS / f"{name}.cube") if p.exists()]
        state = f"installed ({', '.join(have)})" if have else "missing"
        print(f"  {name:18s} preset {pid:16s} {state}")
        print(f"      {GMIC_BASE}/{pack}/clut/{name}.png   (HaldCLUT, 64^3)")
        print(f"      {GMIC_BASE}/{pack}/clut/{name}.zip   (.cube, 13^3)")
        print(f"      without it: {fallback}")


def fetch(cube: bool) -> None:
    USER_LUTS.mkdir(parents=True, exist_ok=True)
    for pack, name, _pid, _fb in WANTED:
        if cube:
            data = _get(f"{GMIC_BASE}/{pack}/clut/{name}.zip")
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                cubes = [n for n in zf.namelist() if n.lower().endswith(".cube")]
                if not cubes:
                    raise RuntimeError(f"No .cube inside {name}.zip")
                out, payload = USER_LUTS / f"{name}.cube", zf.read(cubes[0])
        else:
            out, payload = USER_LUTS / f"{name}.png", _get(f"{GMIC_BASE}/{pack}/clut/{name}.png")
        out.write_bytes(payload)
        print(f"OK {out.name:24s} {len(payload):>8d} B")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fetch", action="store_true", help="download into ./luts")
    ap.add_argument("--cube", action="store_true", help="fetch .cube instead of HaldCLUT .png")
    args = ap.parse_args()
    if args.fetch:
        fetch(args.cube)
    list_presets()
    return 0


if __name__ == "__main__":
    sys.exit(main())
