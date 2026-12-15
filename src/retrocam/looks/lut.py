"""3D LUT loader (.cube with numpy cache) + C Color3DLUT + NumPy trilinear reference."""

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
