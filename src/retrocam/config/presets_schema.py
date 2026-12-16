"""Typed preset definitions and validation for config/presets.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class PresetValidationError(ValueError):
    """Raised when config/presets.yaml fails validation."""


@dataclass(frozen=True)
class PresetLutConfig:
    pack: str
    name: str
    file: str
    strength: float = 1.0
    # optional: the file is user-fetched (./luts) and may be missing; then `fallback`
    # (a bundled file or builtin:<name>) is used, or the preset runs without a LUT
    optional: bool = False
    fallback: str | None = None


@dataclass(frozen=True)
class PresetToneConfig:
    fade: float = 0.0
    highlight_rolloff: float = 0.0
    contrast: float = 0.0
    # Optional master tone curve: (input, output) points in 0..1, applied to R, G and B
    curve: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class PresetColorConfig:
    shadow_tint: tuple[int, int, int] = (0, 0, 0)
    highlight_tint: tuple[int, int, int] = (0, 0, 0)
    temperature: float = 0.0
    saturation: float = 1.0


@dataclass(frozen=True)
class PresetGrainConfig:
    amount: float = 0.0
    size: float = 1.4
    mono: bool = False


@dataclass(frozen=True)
class PresetChemistryConfig:
    edge_streak: float = 0.0
    corner_blotch: float = 0.0
    haze: float = 0.0
    reticulation: float = 0.0


@dataclass(frozen=True)
class PresetLightLeakConfig:
    chance: float = 0.0
    strength: float = 0.0


@dataclass(frozen=True)
class PresetFrameConfig:
    style: str = "none"  # none | square_classic | mini_portrait | wide_landscape | sprocket_35mm
    tint: str = "white"  # white | cream | aged | black


@dataclass(frozen=True)
class PresetStampConfig:
    type: str = "none"  # none | caption | led_7seg
    text: str = "{date:%d.%m.%y}"


@dataclass(frozen=True)
class PresetDefinition:
    id: str
    label: str
    short_label: str
    group: str
    group_code: str
    description: str
    pack_counter: bool = False
    developing_anim: bool = False
    lut: PresetLutConfig | None = None
    tone: PresetToneConfig = field(default_factory=PresetToneConfig)
    color: PresetColorConfig = field(default_factory=PresetColorConfig)
    grain: PresetGrainConfig = field(default_factory=PresetGrainConfig)
    vignette: float = 0.0
    bloom: float = 0.0
    halation: float = 0.0
    softness: float = 0.0
    chromatic_aberration: float = 0.0
    chemistry: PresetChemistryConfig = field(default_factory=PresetChemistryConfig)
    light_leak: PresetLightLeakConfig = field(default_factory=PresetLightLeakConfig)
    dust_scratches: float = 0.0
    flash_falloff: float = 0.0
    pixel_width: int | None = None
    jpeg_quality_override: int | None = None
    frame: PresetFrameConfig = field(default_factory=PresetFrameConfig)
    stamp: PresetStampConfig = field(default_factory=PresetStampConfig)


@dataclass(frozen=True)
class PresetsCatalogue:
    presets: dict[str, PresetDefinition]
    ordered_ids: tuple[str, ...]
    default_favorites: tuple[str, ...]
    max_favorites: int
    pack_capacity: int


def _clamp_f(val: Any, lo: float, hi: float, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise PresetValidationError(f"{name} must be numeric, got {val!r}")
    f = float(val)
    if f < lo or f > hi:
        raise PresetValidationError(f"{name}={f} out of range [{lo}, {hi}]")
    return f


def _rgb_triplet(val: Any, name: str) -> tuple[int, int, int]:
    if val is None:
        return (0, 0, 0)
    if not isinstance(val, list) or len(val) != 3:
        raise PresetValidationError(f"{name} must be a 3-element RGB offset list")
    return (int(val[0]), int(val[1]), int(val[2]))


def _curve_points(val: Any, name: str) -> tuple[tuple[float, float], ...]:
    if not val:
        return ()
    if not isinstance(val, list) or len(val) < 2:
        raise PresetValidationError(f"{name} must be a list of at least two [in, out] points")
    pts: list[tuple[float, float]] = []
    for i, pt in enumerate(val):
        if not isinstance(pt, list) or len(pt) != 2:
            raise PresetValidationError(f"{name}[{i}] must be [in, out]")
        pts.append((_clamp_f(pt[0], 0.0, 1.0, f"{name}[{i}].in"), _clamp_f(pt[1], 0.0, 1.0, f"{name}[{i}].out")))
    xs = [p[0] for p in pts]
    if any(b <= a for a, b in zip(xs, xs[1:])):
        raise PresetValidationError(f"{name} inputs must increase strictly")
    return tuple(pts)


def validate_presets_dict(raw: dict[str, Any]) -> PresetsCatalogue:
    """Parse and validate config/presets.yaml into typed PresetDefinition entries."""
    if not isinstance(raw, dict):
        raise PresetValidationError("presets.yaml must parse as a YAML mapping")

    meta = raw.get("presets_meta") or {}
    raw_list = raw.get("presets")
    if not isinstance(raw_list, list) or not raw_list:
        raise PresetValidationError("presets.yaml must define a non-empty 'presets' list")

    presets: dict[str, PresetDefinition] = {}
    ordered_ids: list[str] = []

    valid_frames = ("none", "square_classic", "mini_portrait", "wide_landscape", "sprocket_35mm")
    valid_tints = ("white", "cream", "aged", "black")
    valid_stamps = ("none", "caption", "led_7seg")

    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            raise PresetValidationError(f"presets[{idx}] must be a mapping")
        pid = str(item.get("id", "")).strip()
        label = str(item.get("label", "")).strip()
        short_label = str(item.get("short_label", label[:8])).strip()
        group = str(item.get("group", "Other")).strip()
        group_code = str(item.get("group_code", "")).strip()
        desc = str(item.get("description", "")).strip()
        if not pid or not label:
            raise PresetValidationError(f"presets[{idx}] requires id and label")
        if pid in presets:
            raise PresetValidationError(f"Duplicate preset id: {pid}")

        lut_cfg: PresetLutConfig | None = None
        if item.get("lut"):
            l = item["lut"]
            lut_cfg = PresetLutConfig(
                pack=str(l["pack"]),
                name=str(l["name"]),
                file=str(l["file"]),
                strength=_clamp_f(l.get("strength", 1.0), 0.0, 1.0, f"{pid}.lut.strength"),
                optional=bool(l.get("optional", False)),
                fallback=str(l["fallback"]) if l.get("fallback") else None,
            )

        t = item.get("tone") or {}
        tone_cfg = PresetToneConfig(
            fade=_clamp_f(t.get("fade", 0.0), 0.0, 0.25, f"{pid}.tone.fade"),
            highlight_rolloff=_clamp_f(t.get("highlight_rolloff", 0.0), -0.5, 1.0, f"{pid}.tone.highlight_rolloff"),
            contrast=_clamp_f(t.get("contrast", 0.0), -0.6, 0.6, f"{pid}.tone.contrast"),
            curve=_curve_points(t.get("curve"), f"{pid}.tone.curve"),
        )

        c = item.get("color") or {}
        color_cfg = PresetColorConfig(
            shadow_tint=_rgb_triplet(c.get("shadow_tint"), f"{pid}.color.shadow_tint"),
            highlight_tint=_rgb_triplet(c.get("highlight_tint"), f"{pid}.color.highlight_tint"),
            temperature=_clamp_f(c.get("temperature", 0.0), -0.5, 0.5, f"{pid}.color.temperature"),
            saturation=_clamp_f(c.get("saturation", 1.0), 0.0, 2.0, f"{pid}.color.saturation"),
        )

        g = item.get("grain") or {}
        grain_cfg = PresetGrainConfig(
            amount=_clamp_f(g.get("amount", 0.0), 0.0, 1.0, f"{pid}.grain.amount"),
            size=_clamp_f(g.get("size", 1.4), 1.0, 3.0, f"{pid}.grain.size"),
            mono=bool(g.get("mono", False)),
        )

        ch = item.get("chemistry") or {}
        chem_cfg = PresetChemistryConfig(
            edge_streak=_clamp_f(ch.get("edge_streak", 0.0), 0.0, 1.0, f"{pid}.chemistry.edge_streak"),
            corner_blotch=_clamp_f(ch.get("corner_blotch", 0.0), 0.0, 1.0, f"{pid}.chemistry.corner_blotch"),
            haze=_clamp_f(ch.get("haze", 0.0), 0.0, 1.0, f"{pid}.chemistry.haze"),
            reticulation=_clamp_f(ch.get("reticulation", 0.0), 0.0, 1.0, f"{pid}.chemistry.reticulation"),
        )

        ll = item.get("light_leak") or {}
        leak_cfg = PresetLightLeakConfig(
            chance=_clamp_f(ll.get("chance", 0.0), 0.0, 1.0, f"{pid}.light_leak.chance"),
            strength=_clamp_f(ll.get("strength", 0.0), 0.0, 0.6, f"{pid}.light_leak.strength"),
        )

        fr = item.get("frame") or {}
        fr_style = str(fr.get("style", "none")).strip()
        fr_tint = str(fr.get("tint", "white")).strip()
        if fr_style not in valid_frames:
            raise PresetValidationError(f"{pid}.frame.style invalid: {fr_style!r}")
        if fr_tint not in valid_tints:
            raise PresetValidationError(f"{pid}.frame.tint invalid: {fr_tint!r}")

        st = item.get("stamp") or {}
        st_type = str(st.get("type", "none")).strip()
        if st_type not in valid_stamps:
            raise PresetValidationError(f"{pid}.stamp.type invalid: {st_type!r}")

        px_w = item.get("pixel_width")
        if px_w is not None and not (320 <= int(px_w) <= 2592):
            raise PresetValidationError(f"{pid}.pixel_width out of range: {px_w}")
        jq = item.get("jpeg_quality_override")
        if jq is not None and not (35 <= int(jq) <= 100):
            raise PresetValidationError(f"{pid}.jpeg_quality_override out of range: {jq}")

        pdef = PresetDefinition(
            id=pid,
            label=label,
            short_label=short_label,
            group=group,
            group_code=group_code,
            description=desc,
            pack_counter=bool(item.get("pack_counter", False)),
            developing_anim=bool(item.get("developing_anim", False)),
            lut=lut_cfg,
            tone=tone_cfg,
            color=color_cfg,
            grain=grain_cfg,
            vignette=_clamp_f(item.get("vignette", 0.0), 0.0, 1.0, f"{pid}.vignette"),
            bloom=_clamp_f(item.get("bloom", 0.0), 0.0, 1.0, f"{pid}.bloom"),
            halation=_clamp_f(item.get("halation", 0.0), 0.0, 1.0, f"{pid}.halation"),
            softness=_clamp_f(item.get("softness", 0.0), 0.0, 1.5, f"{pid}.softness"),
            chromatic_aberration=_clamp_f(item.get("chromatic_aberration", 0.0), 0.0, 1.5, f"{pid}.chromatic_aberration"),
            chemistry=chem_cfg,
            light_leak=leak_cfg,
            dust_scratches=_clamp_f(item.get("dust_scratches", 0.0), 0.0, 1.0, f"{pid}.dust_scratches"),
            flash_falloff=_clamp_f(item.get("flash_falloff", 0.0), 0.0, 1.0, f"{pid}.flash_falloff"),
            pixel_width=int(px_w) if px_w is not None else None,
            jpeg_quality_override=int(jq) if jq is not None else None,
            frame=PresetFrameConfig(style=fr_style, tint=fr_tint),
            stamp=PresetStampConfig(type=st_type, text=str(st.get("text", "{date:%d.%m.%y}"))),
        )
        presets[pid] = pdef
        ordered_ids.append(pid)

    if "none" not in presets:
        raise PresetValidationError("presets.yaml must include baseline preset id 'none'")

    max_favs = max(1, min(12, int(meta.get("max_favorites", 6))))
    pack_cap = max(1, min(20, int(meta.get("pack_capacity", 8))))
    favs = [str(f) for f in (meta.get("default_favorites") or []) if str(f) in presets][:max_favs]
    return PresetsCatalogue(
        presets=presets,
        ordered_ids=tuple(ordered_ids),
        default_favorites=tuple(favs),
        max_favorites=max_favs,
        pack_capacity=pack_cap,
    )
