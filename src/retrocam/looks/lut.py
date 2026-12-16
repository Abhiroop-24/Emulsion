"""3D LUT loading (.cube and HaldCLUT .png), lookup paths, Pillow apply, NumPy reference.

LUTs are looked up first in the user folder `./luts` (files you fetched yourself,
never committed; see tools/gmic_presets.py), then in the bundled `assets/luts`
(CC BY-SA 4.0 only, see CREDITS.md). `builtin:<name>` LUTs are generated in code.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import numpy as np
from PIL import Image, ImageFilter


@dataclass(frozen=True)
class CubeLut:
    title: str
    size: int
    table_flat: tuple[float, ...]
    table_np: np.ndarray  # shape (size, size, size, 3) indexed [b, g, r, rgb] in [0..1]


_LUT_CACHE: dict[Path, CubeLut] = {}
_BUILTIN_CACHE: dict[str, CubeLut] = {}

REPO_ROOT = Path(__file__).resolve().parents[3]
USER_LUTS_DIR = REPO_ROOT / "luts"
BUNDLED_LUTS_DIR = REPO_ROOT / "assets" / "luts"
LUT_EXTENSIONS = (".cube", ".png")
# Pillow's Color3DLUT is fastest and lightest at small sizes; big Hald tables are resampled
MAX_APPLY_SIZE = 33
_PILLOW_LUT_FILTER_CACHE: dict[tuple[Path, int], ImageFilter.Color3DLUT] = {}


def load_cube_lut(path: Path) -> CubeLut:
    """Parse an Adobe/Iridas .cube 3D LUT file and cache its numpy & flat tables."""
    resolved = path.resolve()
    cached = _LUT_CACHE.get(resolved)
    if cached is not None:
        return cached

    title = path.stem
    size = 0
    rows: list[tuple[float, float, float]] = []
    with path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("TITLE"):
                title = line.split(None, 1)[1].strip('"') if " " in line else title
                continue
            if line.startswith("LUT_3D_SIZE"):
                size = int(line.split()[1])
                continue
            if line.startswith(("DOMAIN_MIN", "DOMAIN_MAX", "LUT_1D_SIZE")):
                continue
            parts = line.split()
            if len(parts) == 3:
                rows.append((float(parts[0]), float(parts[1]), float(parts[2])))

    if size <= 1 or len(rows) != size ** 3:
        raise ValueError(f"Invalid .cube LUT {path}: size={size}, rows={len(rows)}")

    arr = np.asarray(rows, dtype=np.float32).reshape((size, size, size, 3))
    flat = tuple(float(v) for row in rows for v in row)
    lut = CubeLut(title=title, size=size, table_flat=flat, table_np=arr)
    _LUT_CACHE[resolved] = lut
    return lut


def _from_table(title: str, arr: np.ndarray) -> CubeLut:
    arr = np.ascontiguousarray(arr, dtype=np.float32)
    flat = tuple(float(v) for v in arr.reshape(-1))
    return CubeLut(title=title, size=int(arr.shape[0]), table_flat=flat, table_np=arr)


def resample_lut_table(table: np.ndarray, size: int) -> np.ndarray:
    """Trilinear resample of a [b, g, r, 3] table to `size` points per axis."""
    src = table.shape[0]
    if src == size:
        return table
    pos = np.linspace(0.0, src - 1, size, dtype=np.float32)
    i0 = np.clip(np.floor(pos).astype(np.int32), 0, src - 2)
    f = pos - i0
    out = table
    # Separable: interpolate one axis at a time (axes 0=b, 1=g, 2=r)
    for axis in range(3):
        a = np.take(out, i0, axis=axis)
        b = np.take(out, i0 + 1, axis=axis)
        shape = [1, 1, 1, 1]
        shape[axis] = size
        w = f.reshape(shape)
        out = a * (1.0 - w) + b * w
    return out.astype(np.float32)


def load_hald_lut(path: Path) -> CubeLut:
    """Parse a HaldCLUT image (level L: L^3 x L^3 pixels, L^2 points per axis, red fastest)."""
    resolved = path.resolve()
    cached = _LUT_CACHE.get(resolved)
    if cached is not None:
        return cached
    with Image.open(path) as im:
        rgb = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0
    side = rgb.shape[1]
    level = int(round(side ** (1.0 / 3.0)))
    if rgb.shape[0] != side or level ** 3 != side or level < 2:
        raise ValueError(f"Not a HaldCLUT image {path}: {rgb.shape[1]}x{rgb.shape[0]}")
    n = level * level
    table = rgb.reshape(n, n, n, 3)  # pixel index = r + g*n + b*n*n -> [b, g, r]
    if n > MAX_APPLY_SIZE:
        table = resample_lut_table(table, MAX_APPLY_SIZE)
    lut = _from_table(path.stem, table)
    _LUT_CACHE[resolved] = lut
    return lut


def load_lut(path: Path) -> CubeLut:
    """Load a .cube or HaldCLUT .png LUT (cached), resampled to at most MAX_APPLY_SIZE."""
    if path.suffix.lower() == ".png":
        return load_hald_lut(path)
    lut = load_cube_lut(path)
    if lut.size > MAX_APPLY_SIZE:
        resolved = path.resolve()
        lut = _from_table(lut.title, resample_lut_table(lut.table_np, MAX_APPLY_SIZE))
        _LUT_CACHE[resolved] = lut
    return lut


def resolve_lut_path(name: str, bundled_dir: Path | None = None) -> Path | None:
    """Find a LUT by file name: user ./luts first, then the bundled folder.

    The extension is a preference, not a requirement: `pink_fade.cube` also
    matches `pink_fade.png` (and the other way round).
    """
    stem = Path(name).stem
    pref = Path(name).suffix.lower()
    exts = [pref] + [e for e in LUT_EXTENSIONS if e != pref] if pref in LUT_EXTENSIONS else list(LUT_EXTENSIONS)
    for folder in (USER_LUTS_DIR, bundled_dir or BUNDLED_LUTS_DIR):
        for ext in exts:
            cand = folder / f"{stem}{ext}"
            if cand.is_file():
                return cand
    return None


def get_lut(name: str, bundled_dir: Path | None = None) -> CubeLut | None:
    """LUT by file name or `builtin:<name>`; None when the file is not installed."""
    if name.startswith("builtin:"):
        return builtin_lut(name.split(":", 1)[1])
    path = resolve_lut_path(name, bundled_dir)
    return load_lut(path) if path is not None else None


def builtin_lut(name: str) -> CubeLut:
    """LUTs generated in code (original RetroCam work, no third-party data)."""
    cached = _BUILTIN_CACHE.get(name)
    if cached is not None:
        return cached
    size = 17
    c = np.linspace(0.0, 1.0, size, dtype=np.float32)
    b, g, r = np.meshgrid(c, c, c, indexing="ij")
    if name == "faux_ir":
        # Colour-infrared emulation: foliage turns bright red/magenta (leaves reflect IR
        # strongly), reds and oranges go warm yellow, skies stay blue. The mixing rows sum
        # to 1 so greys stay grey; the foliage term only acts where green beats R and B.
        veg = np.clip(g - np.maximum(r, b), 0.0, 1.0)
        nr = np.clip(0.45 * r + 0.60 * g - 0.05 * b + 2.4 * veg, 0.0, 1.0)
        ng = np.clip(0.50 * r + 0.35 * g + 0.15 * b - 0.6 * veg, 0.0, 1.0)
        nb = np.clip(0.05 * r + 0.10 * g + 0.85 * b + 0.9 * veg, 0.0, 1.0)
        arr = np.stack([nr, ng, nb], axis=-1)
        arr = np.clip((arr - 0.5) * 1.12 + 0.5, 0.0, 1.0)
    else:
        raise KeyError(f"Unknown builtin LUT {name!r}")
    lut = _from_table(f"builtin:{name}", arr)
    _BUILTIN_CACHE[name] = lut
    return lut


def build_identity_lut(size: int = 13) -> CubeLut:
    coords = np.linspace(0.0, 1.0, size, dtype=np.float32)
    b, g, r = np.meshgrid(coords, coords, coords, indexing="ij")
    arr = np.stack([r, g, b], axis=-1)
    flat = tuple(float(x) for x in arr.reshape(-1))
    return CubeLut(title="identity", size=size, table_flat=flat, table_np=arr)


def apply_lut_pillow(img: Image.Image, lut: CubeLut, strength: float = 1.0) -> Image.Image:
    """Fast C-accelerated pre-blended Pillow Color3DLUT application (single pass, no full-res Image.blend)."""
    s = max(0.0, min(1.0, float(strength)))
    if s <= 0.0:
        return img
    sq = int(round(s * 50.0))
    if sq <= 0:
        return img
    key = (Path(lut.title), lut.size, sq)
    c3d = _PILLOW_LUT_FILTER_CACHE.get(key)
    if c3d is None:
        eff = min(1.0, sq / 50.0)
        if eff >= 0.999:
            flat_tbl = lut.table_flat
        else:
            id_arr = build_identity_lut(lut.size).table_np
            blended = id_arr * (1.0 - eff) + lut.table_np * eff
            flat_tbl = tuple(float(v) for v in blended.reshape(-1))
        c3d = ImageFilter.Color3DLUT(lut.size, flat_tbl)
        if len(_PILLOW_LUT_FILTER_CACHE) > 96:
            _PILLOW_LUT_FILTER_CACHE.clear()
        _PILLOW_LUT_FILTER_CACHE[key] = c3d
    return img.filter(c3d)


def apply_lut_trilinear_reference(arr_rgb: np.ndarray, lut: CubeLut, strength: float = 1.0) -> np.ndarray:
    """Pure NumPy trilinear 3D LUT interpolation reference (strip-wise, memory safe)."""
    s = max(0.0, min(1.0, float(strength)))
    if s <= 0.0:
        return arr_rgb

    sz = lut.size
    table = lut.table_np  # [b, g, r, 3]
    out = np.empty_like(arr_rgb)
    scale = np.float32((sz - 1) / 255.0)
    strip = 81
    for y0 in range(0, arr_rgb.shape[0], strip):
        y1 = min(arr_rgb.shape[0], y0 + strip)
        sub = arr_rgb[y0:y1].astype(np.float32) * scale
        r_f, g_f, b_f = sub[..., 0], sub[..., 1], sub[..., 2]
        r0 = np.clip(np.floor(r_f).astype(np.int32), 0, sz - 2)
        g0 = np.clip(np.floor(g_f).astype(np.int32), 0, sz - 2)
        b0 = np.clip(np.floor(b_f).astype(np.int32), 0, sz - 2)
        dr = (r_f - r0)[..., None]
        dg = (g_f - g0)[..., None]
        db = (b_f - b0)[..., None]
        ir, ig, ib = 1.0 - dr, 1.0 - dg, 1.0 - db

        c000 = table[b0, g0, r0]
        c001 = table[b0, g0, r0 + 1]
        c010 = table[b0, g0 + 1, r0]
        c011 = table[b0, g0 + 1, r0 + 1]
        c100 = table[b0 + 1, g0, r0]
        c101 = table[b0 + 1, g0, r0 + 1]
        c110 = table[b0 + 1, g0 + 1, r0]
        c111 = table[b0 + 1, g0 + 1, r0 + 1]

        res = (
            c000 * (ib * ig * ir)
            + c001 * (ib * ig * dr)
            + c010 * (ib * dg * ir)
            + c011 * (ib * dg * dr)
            + c100 * (db * ig * ir)
            + c101 * (db * ig * dr)
            + c110 * (db * dg * ir)
            + c111 * (db * dg * dr)
        ) * 255.0

        if s < 0.999:
            res = arr_rgb[y0:y1].astype(np.float32) * (1.0 - s) + res * s
        out[y0:y1] = np.clip(res + 0.5, 0.0, 255.0).astype(np.uint8)
    return out
