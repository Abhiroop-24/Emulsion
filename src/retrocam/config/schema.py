"""Typed configuration dataclasses and strict validation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from retrocam.config.presets_schema import PresetsCatalogue, validate_presets_dict


class ConfigValidationError(ValueError):
    """Raised when configuration YAML files fail schema or range checks."""


@dataclass(frozen=True)
class AppSettings:
    name: str
    version: str
    logical_width: int
    logical_height: int
    target_fps: int
    display_backend: str
    fullscreen: bool
    hide_cursor: bool
    theme_mode: str
    data_dir: Path
    dcim_dir: Path
    log_dir: Path
    nocam_flag_path: Path
    display: str = "hdmi"  # "hdmi" | "spi" | "both" (both = HDMI window + SPI mirror)

    @property
    def uses_spi(self) -> bool:
        return self.display in ("spi", "both")


@dataclass(frozen=True)
class DefaultsSettings:
    look: str
    look_strength: float
    image_size: str
    save_dng: bool
    save_original: bool
    date_stamp: bool
    self_timer_sec: int
    burst_count: int
    frames_enabled: bool = True
    artifacts_enabled: bool = True
    pack_counter_enabled: bool = True
    live_look_preview: bool = True


@dataclass(frozen=True)
class SyncSettings:
    enabled: bool
    remote_name: str
    remote_folder: str
    bwlimit_kbps: int
    poll_interval_sec: int
    delete_after_upload: bool


@dataclass(frozen=True)
class PhoneSettings:
    """Phone gallery served on the local network (QR code on the camera)."""

    enabled: bool = True
    port: int = 8080
    allow_delete: bool = True
    remote_shutter: bool = True


# Identity: raw touch coordinates == screen pixels (uncalibrated)
_IDENTITY_TOUCH = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)


@dataclass(frozen=True)
class SpiDisplaySettings:
    """Waveshare 3.5" (A) SPI panel (ILI9486 + ADS7846 touch), used when app.display is spi/both."""

    width: int = 480
    height: int = 320
    fb_device: str = "auto"          # "auto" = the fbtft framebuffer (name fb_*)
    sw_rotate: int = 0               # extra software rotation; prefer the overlay's rotate=
    touch_enabled: bool = True
    touch_device: str = "auto"       # "auto" = the evdev device named "ADS7846 Touchscreen"
    # screen_x = a*raw_x + b*raw_y + c ; screen_y = d*raw_x + e*raw_y + f (tools/touch_calibrate.py)
    touch_matrix: tuple[float, float, float, float, float, float] = _IDENTITY_TOUCH


@dataclass(frozen=True)
class StreamConfig:
    width: int
    height: int
    sensor_width: int
    sensor_height: int
    pixel_format: str
    buffer_count: int
    fps_target: int


@dataclass(frozen=True)
class CleanSettings:
    """Still cleaning stage (see retrocam.pipeline.clean). Every field is optional in YAML."""

    enabled: bool = True
    target_megapixels: float = 2.0
    chroma_median: int = 5           # median kernel on half-size Cb/Cr (odd, 0 = off)
    chroma_blur: float = 1.5         # gaussian radius on half-size Cb/Cr
    luma_denoise: float = 0.6        # 0..1 blend of the thresholded blur
    luma_denoise_radius: float = 1.0
    luma_denoise_threshold: int = 6  # DN; differences above ~2x this are treated as edges
    sharpen_radius: float = 1.1
    sharpen_percent: int = 70
    sharpen_threshold: int = 3
    ev_bias: float = -0.3            # applied at capture; roll-off gives it back in the midtones
    rolloff_knee: float = 0.80       # output level where the shoulder starts (0..1)
    isp_sharpness: float = 0.0       # ISP sharpen for stills (we sharpen ourselves, after denoise)
    isp_noise_reduction: int = 2     # libcamera NoiseReductionMode for stills (2 = HighQuality)

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class StillConfig:
    width: int
    height: int
    pixel_format: str
    buffer_count: int
    jpeg_quality: int
    mild_sharpen: bool
    clean: CleanSettings = field(default_factory=CleanSettings)


@dataclass(frozen=True)
class IsoGainEntry:
    iso: int
    gain: float


@dataclass(frozen=True)
class WbPreset:
    name: str
    awb_enable: bool
    awb_mode: int
    kelvin: int | None
    colour_gains: tuple[float, float] | None = None


@dataclass(frozen=True)
class CameraSettings:
    tuning_file: Path
    rotation_deg: int
    preview: StreamConfig
    still: StillConfig
    iso_gain_map: tuple[IsoGainEntry, ...]
    shutter_presets_us: tuple[int, ...]
    wb_presets: dict[str, WbPreset]


@dataclass(frozen=True)
class SceneDefinition:
    key: str
    label: str
    description: str
    controls: dict[str, Any]
    postprocess: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CalibrationSettings:
    enabled: bool
    mode: str
    max_gain: float
    strength: float
    radial_coeffs_rgb: dict[str, tuple[float, float]]
    grid_shape: tuple[int, int]
    grid_r: list[list[float]] | None
    grid_g: list[list[float]] | None
    grid_b: list[list[float]] | None
    hot_pixel_mitigation: bool
    hot_pixel_threshold_ratio: float


FLASH_DRIVERS = ("none", "mock", "gpio_led", "button")
FLASH_MODES = ("off", "auto", "on", "fill")


@dataclass(frozen=True)
class FlashGpioLed:
    pin: int = 17
    active_high: bool = True


@dataclass(frozen=True)
class FlashButton:
    pin: int = 27
    active_high: bool = True
    press_ms: int = 80          # how long one "press" closes the light's button
    gap_ms: int = 150           # pause between presses
    on_presses: int = 1         # presses from off to the wanted brightness
    off_action: str = "press"   # "press" (off_presses more presses) or "hold" (one long press)
    off_presses: int = 1
    off_hold_ms: int = 1500
    settle_ms: int = 150        # time for the light to reach full brightness


@dataclass(frozen=True)
class FlashSettings:
    """Flash (continuous light) settings, config/flash.yaml. See docs/FLASH_WIRING.md."""

    driver: str = "none"
    default_mode: str = "auto"
    max_on_ms: int = 2000       # hard limit per firing (watchdog forces off)
    min_gap_ms: int = 2000      # light stays off at least this long between firings
    auto_lux_below: float = 60.0
    auto_gain_above: float = 6.0
    ae_settle_max_ms: int = 1200
    gpio_led: FlashGpioLed = field(default_factory=FlashGpioLed)
    button: FlashButton = field(default_factory=FlashButton)


@dataclass(frozen=True)
class RetroCamConfig:
    app: AppSettings
    defaults: DefaultsSettings
    sync: SyncSettings
    camera: CameraSettings
    scenes: dict[str, SceneDefinition]
    calibration: CalibrationSettings
    presets: PresetsCatalogue
    flash: FlashSettings = field(default_factory=FlashSettings)
    phone: PhoneSettings = field(default_factory=PhoneSettings)
    spi: SpiDisplaySettings = field(default_factory=SpiDisplaySettings)

    @property
    def canvas_size(self) -> tuple[int, int]:
        """UI canvas: 480x320 whenever the SPI panel is in use, else the 4:3 HDMI canvas."""
        if self.app.uses_spi:
            return (self.spi.width, self.spi.height)
        return (self.app.logical_width, self.app.logical_height)


def _parse_spi_settings(raw: Any) -> SpiDisplaySettings:
    sec = raw or {}
    if not isinstance(sec, dict):
        raise ConfigValidationError("spi must be a mapping")
    d = SpiDisplaySettings()
    matrix = sec.get("touch_matrix", list(d.touch_matrix))
    if (
        not isinstance(matrix, (list, tuple)) or len(matrix) != 6
        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in matrix)
    ):
        raise ConfigValidationError("spi.touch_matrix must be a list of 6 numbers")
    rot = sec.get("sw_rotate", d.sw_rotate)
    if rot not in (0, 90, 180, 270):
        raise ConfigValidationError("spi.sw_rotate must be 0, 90, 180 or 270")
    return SpiDisplaySettings(
        width=_require_int({"width": sec.get("width", d.width)}, "width", 160, 1920, "spi"),
        height=_require_int({"height": sec.get("height", d.height)}, "height", 120, 1440, "spi"),
        fb_device=str(sec.get("fb_device", d.fb_device)),
        sw_rotate=int(rot),
        touch_enabled=bool(sec.get("touch_enabled", d.touch_enabled)),
        touch_device=str(sec.get("touch_device", d.touch_device)),
        touch_matrix=tuple(float(v) for v in matrix),  # type: ignore[arg-type]
    )


def _require_dict(obj: Any, ctx: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise ConfigValidationError(f"{ctx} must be a mapping")
    return obj


def _require_int(obj: dict[str, Any], key: str, min_val: int, max_val: int, ctx: str) -> int:
    if key not in obj or isinstance(obj[key], bool) or not isinstance(obj[key], int):
        raise ConfigValidationError(f"{ctx}.{key} must be an integer")
    val = obj[key]
    if val < min_val or val > max_val:
        raise ConfigValidationError(f"{ctx}.{key}={val} out of range [{min_val}, {max_val}]")
    return val


def _require_float(obj: dict[str, Any], key: str, min_val: float, max_val: float, ctx: str) -> float:
    if key not in obj or isinstance(obj[key], bool) or not isinstance(obj[key], (int, float)):
        raise ConfigValidationError(f"{ctx}.{key} must be a number")
    val = float(obj[key])
    if val < min_val or val > max_val:
        raise ConfigValidationError(f"{ctx}.{key}={val} out of range [{min_val}, {max_val}]")
    return val


def parse_flash_settings(raw: Any) -> FlashSettings:
    if raw is None:
        return FlashSettings()
    top = _require_dict(raw, "flash.yaml")
    d = _require_dict(top.get("flash", top), "flash")
    ctx = "flash"
    driver = _require_str(d, "driver", ctx, FLASH_DRIVERS) if "driver" in d else "none"
    mode = _require_str(d, "default_mode", ctx, FLASH_MODES) if "default_mode" in d else "auto"
    base = FlashSettings()

    def opt_int(src: dict[str, Any], key: str, lo: int, hi: int, default: int, c: str) -> int:
        return _require_int(src, key, lo, hi, c) if key in src else default

    led_raw = _require_dict(d.get("gpio_led") or {}, "flash.gpio_led")
    led = FlashGpioLed(
        pin=opt_int(led_raw, "pin", 2, 27, base.gpio_led.pin, "flash.gpio_led"),
        active_high=_require_bool(led_raw, "active_high", "flash.gpio_led") if "active_high" in led_raw else True,
    )
    b = _require_dict(d.get("button") or {}, "flash.button")
    bc = "flash.button"
    db = base.button
    button = FlashButton(
        pin=opt_int(b, "pin", 2, 27, db.pin, bc),
        active_high=_require_bool(b, "active_high", bc) if "active_high" in b else True,
        press_ms=opt_int(b, "press_ms", 20, 1000, db.press_ms, bc),
        gap_ms=opt_int(b, "gap_ms", 20, 2000, db.gap_ms, bc),
        on_presses=opt_int(b, "on_presses", 1, 6, db.on_presses, bc),
        off_action=_require_str(b, "off_action", bc, ("press", "hold")) if "off_action" in b else db.off_action,
        off_presses=opt_int(b, "off_presses", 1, 6, db.off_presses, bc),
        off_hold_ms=opt_int(b, "off_hold_ms", 200, 5000, db.off_hold_ms, bc),
        settle_ms=opt_int(b, "settle_ms", 0, 1000, db.settle_ms, bc),
    )
    return FlashSettings(
        driver=driver,
        default_mode=mode,
        # Never above 2 s on or below 2 s off, whatever the YAML says
        max_on_ms=opt_int(d, "max_on_ms", 300, 2000, base.max_on_ms, ctx),
        min_gap_ms=opt_int(d, "min_gap_ms", 2000, 60000, base.min_gap_ms, ctx),
        auto_lux_below=_require_float(d, "auto_lux_below", 0.0, 5000.0, ctx) if "auto_lux_below" in d else base.auto_lux_below,
        auto_gain_above=_require_float(d, "auto_gain_above", 1.0, 16.0, ctx) if "auto_gain_above" in d else base.auto_gain_above,
        ae_settle_max_ms=opt_int(d, "ae_settle_max_ms", 100, 1300, base.ae_settle_max_ms, ctx),
        gpio_led=led,
        button=button,
    )


def _parse_clean(raw: Any) -> CleanSettings:
    if raw is None:
        return CleanSettings()
    d = _require_dict(raw, "camera.still.clean")
    base = CleanSettings()
    ranges: dict[str, tuple[float, float]] = {
        "target_megapixels": (0.3, 5.1),
        "chroma_blur": (0.0, 6.0),
        "luma_denoise": (0.0, 1.0),
        "luma_denoise_radius": (0.3, 3.0),
        "sharpen_radius": (0.3, 3.0),
        "ev_bias": (-1.5, 0.0),
        "rolloff_knee": (0.5, 1.0),
        "isp_sharpness": (0.0, 16.0),
    }
    int_ranges: dict[str, tuple[int, int]] = {
        "chroma_median": (0, 9),
        "luma_denoise_threshold": (1, 40),
        "sharpen_percent": (0, 300),
        "sharpen_threshold": (0, 40),
        "isp_noise_reduction": (0, 4),
    }
    kwargs: dict[str, Any] = {}
    for key in d:
        if key == "enabled":
            kwargs[key] = _require_bool(d, key, "camera.still.clean")
        elif key in ranges:
            kwargs[key] = _require_float(d, key, *ranges[key], "camera.still.clean")
        elif key in int_ranges:
            kwargs[key] = _require_int(d, key, *int_ranges[key], "camera.still.clean")
        else:
            raise ConfigValidationError(f"camera.still.clean.{key} is not a known setting")
    return CleanSettings(**{**asdict(base), **kwargs})


def _require_bool(obj: dict[str, Any], key: str, ctx: str) -> bool:
    if key not in obj or not isinstance(obj[key], bool):
        raise ConfigValidationError(f"{ctx}.{key} must be a boolean")
    return obj[key]


def _require_str(obj: dict[str, Any], key: str, ctx: str, choices: tuple[str, ...] | None = None) -> str:
    if key not in obj or not isinstance(obj[key], str) or not obj[key].strip():
        raise ConfigValidationError(f"{ctx}.{key} must be a non-empty string")
    val = obj[key].strip()
    if choices and val not in choices:
        raise ConfigValidationError(f"{ctx}.{key}={val!r} not in {choices}")
    return val


def validate_config_dicts(
    app_raw: dict[str, Any],
    camera_raw: dict[str, Any],
    scenes_raw: dict[str, Any],
    calibration_raw: dict[str, Any],
    presets_raw: dict[str, Any] | None = None,
    flash_raw: dict[str, Any] | None = None,
) -> RetroCamConfig:
    """Validate raw parsed YAML dictionaries into a typed RetroCamConfig."""
    app_sec = _require_dict(app_raw.get("app"), "app")
    def_sec = _require_dict(app_raw.get("defaults"), "defaults")
    sync_sec = _require_dict(app_raw.get("sync"), "sync")

    app_settings = AppSettings(
        name=_require_str(app_sec, "name", "app"),
        version=_require_str(app_sec, "version", "app"),
        logical_width=_require_int(app_sec, "logical_width", 320, 1920, "app"),
        logical_height=_require_int(app_sec, "logical_height", 240, 1440, "app"),
        target_fps=_require_int(app_sec, "target_fps", 10, 60, "app"),
        display_backend=_require_str(app_sec, "display_backend", "app", ("sdl", "headless", "spi_fb")),
        fullscreen=_require_bool(app_sec, "fullscreen", "app"),
        hide_cursor=_require_bool(app_sec, "hide_cursor", "app"),
        theme_mode=_require_str({"theme_mode": app_sec.get("theme_mode", "dark")}, "theme_mode", "app", ("dark", "light")),
        data_dir=Path(_require_str(app_sec, "data_dir", "app")),
        dcim_dir=Path(_require_str(app_sec, "dcim_dir", "app")),
        log_dir=Path(_require_str(app_sec, "log_dir", "app")),
        nocam_flag_path=Path(_require_str(app_sec, "nocam_flag_path", "app")),
        display=_require_str({"display": app_sec.get("display", "hdmi")}, "display", "app", ("hdmi", "spi", "both")),
    )
    if app_settings.logical_width * 3 != app_settings.logical_height * 4:
        raise ConfigValidationError("app logical canvas must maintain strict 4:3 aspect ratio")

    defaults_settings = DefaultsSettings(
        look=_require_str(def_sec, "look", "defaults"),
        look_strength=_require_float(def_sec, "look_strength", 0.0, 1.0, "defaults"),
        image_size=_require_str(def_sec, "image_size", "defaults", ("5mp", "2mp", "vga")),
        save_dng=_require_bool(def_sec, "save_dng", "defaults"),
        save_original=_require_bool(def_sec, "save_original", "defaults"),
        date_stamp=_require_bool(def_sec, "date_stamp", "defaults"),
        self_timer_sec=_require_int(def_sec, "self_timer_sec", 0, 30, "defaults"),
        burst_count=_require_int(def_sec, "burst_count", 1, 5, "defaults"),
        frames_enabled=bool(def_sec.get("frames_enabled", True)),
        artifacts_enabled=bool(def_sec.get("artifacts_enabled", True)),
        pack_counter_enabled=bool(def_sec.get("pack_counter_enabled", True)),
        live_look_preview=bool(def_sec.get("live_look_preview", True)),
    )
    if defaults_settings.self_timer_sec not in (0, 2, 10):
        raise ConfigValidationError("defaults.self_timer_sec must be 0, 2, or 10")

    phone_sec = app_raw.get("phone") or {}
    if not isinstance(phone_sec, dict):
        raise ConfigValidationError("phone must be a mapping")
    phone_settings = PhoneSettings(
        enabled=bool(phone_sec.get("enabled", True)),
        port=_require_int({"port": phone_sec.get("port", 8080)}, "port", 1024, 65535, "phone"),
        allow_delete=bool(phone_sec.get("allow_delete", True)),
        remote_shutter=bool(phone_sec.get("remote_shutter", True)),
    )

    sync_settings = SyncSettings(
        enabled=_require_bool(sync_sec, "enabled", "sync"),
        remote_name=_require_str(sync_sec, "remote_name", "sync"),
        remote_folder=_require_str(sync_sec, "remote_folder", "sync"),
        bwlimit_kbps=_require_int(sync_sec, "bwlimit_kbps", 64, 50000, "sync"),
        poll_interval_sec=_require_int(sync_sec, "poll_interval_sec", 2, 3600, "sync"),
        delete_after_upload=_require_bool(sync_sec, "delete_after_upload", "sync"),
    )

    cam_sec = _require_dict(camera_raw.get("camera"), "camera")
    prev_sec = _require_dict(cam_sec.get("preview"), "camera.preview")
    still_sec = _require_dict(cam_sec.get("still"), "camera.still")

    rotation_deg = _require_int(cam_sec, "rotation_deg", 0, 270, "camera")
    if rotation_deg not in (0, 180):
        raise ConfigValidationError("camera.rotation_deg must be 0 or 180")

    preview_cfg = StreamConfig(
        width=_require_int(prev_sec, "width", 320, 1296, "camera.preview"),
        height=_require_int(prev_sec, "height", 240, 972, "camera.preview"),
        sensor_width=_require_int(prev_sec, "sensor_width", 640, 2592, "camera.preview"),
        sensor_height=_require_int(prev_sec, "sensor_height", 480, 1944, "camera.preview"),
        pixel_format=_require_str(prev_sec, "pixel_format", "camera.preview", ("BGR888", "XBGR8888", "RGB888")),
        buffer_count=_require_int(prev_sec, "buffer_count", 2, 6, "camera.preview"),
        fps_target=_require_int(prev_sec, "fps_target", 10, 60, "camera.preview"),
    )
    if preview_cfg.sensor_width == 1920 and preview_cfg.sensor_height == 1080:
        raise ConfigValidationError("Cropped 1080p sensor mode is forbidden for 4:3 full-FoV live view")

    still_cfg = StillConfig(
        width=_require_int(still_sec, "width", 640, 2592, "camera.still"),
        height=_require_int(still_sec, "height", 480, 1944, "camera.still"),
        pixel_format=_require_str(still_sec, "pixel_format", "camera.still", ("BGR888", "XBGR8888", "RGB888")),
        buffer_count=_require_int(still_sec, "buffer_count", 1, 3, "camera.still"),
        jpeg_quality=_require_int(still_sec, "jpeg_quality", 50, 100, "camera.still"),
        mild_sharpen=_require_bool(still_sec, "mild_sharpen", "camera.still"),
        clean=_parse_clean(still_sec.get("clean")),
    )

    iso_raw = cam_sec.get("iso_gain_map")
    if not isinstance(iso_raw, list) or not iso_raw:
        raise ConfigValidationError("camera.iso_gain_map must be a non-empty list")
    iso_entries: list[IsoGainEntry] = []
    for idx, item in enumerate(iso_raw):
        d = _require_dict(item, f"camera.iso_gain_map[{idx}]")
        iso_entries.append(
            IsoGainEntry(
                iso=_require_int(d, "iso", 50, 12800, f"camera.iso_gain_map[{idx}]"),
                gain=_require_float(d, "gain", 1.0, 63.9375, f"camera.iso_gain_map[{idx}]"),
            )
        )

    shutter_raw = cam_sec.get("shutter_presets_us")
    if not isinstance(shutter_raw, list) or not shutter_raw:
        raise ConfigValidationError("camera.shutter_presets_us must be a non-empty list")
    shutters: list[int] = []
    for idx, val in enumerate(shutter_raw):
        if isinstance(val, bool) or not isinstance(val, int) or not (50 <= val <= 3_066_985):
            raise ConfigValidationError(f"camera.shutter_presets_us[{idx}] invalid: {val!r}")
        shutters.append(val)

    wb_raw = _require_dict(cam_sec.get("wb_presets"), "camera.wb_presets")
    wb_presets: dict[str, WbPreset] = {}
    for wb_key, wb_val in wb_raw.items():
        w = _require_dict(wb_val, f"camera.wb_presets.{wb_key}")
        kelvin_val = w.get("kelvin")
        if kelvin_val is not None and (isinstance(kelvin_val, bool) or not isinstance(kelvin_val, int) or not (1000 <= kelvin_val <= 12000)):
            raise ConfigValidationError(f"camera.wb_presets.{wb_key}.kelvin invalid")
        cg_raw = w.get("colour_gains")
        cg_tuple: tuple[float, float] | None = None
        if cg_raw is not None:
            if not isinstance(cg_raw, list) or len(cg_raw) != 2:
                raise ConfigValidationError(f"camera.wb_presets.{wb_key}.colour_gains must have 2 floats")
            cg_tuple = (float(cg_raw[0]), float(cg_raw[1]))
        wb_presets[wb_key] = WbPreset(
            name=wb_key,
            awb_enable=_require_bool(w, "awb_enable", f"camera.wb_presets.{wb_key}"),
            awb_mode=_require_int(w, "awb_mode", 0, 7, f"camera.wb_presets.{wb_key}"),
            kelvin=kelvin_val,
            colour_gains=cg_tuple,
        )

    camera_settings = CameraSettings(
        tuning_file=Path(_require_str(cam_sec, "tuning_file", "camera")),
        rotation_deg=rotation_deg,
        preview=preview_cfg,
        still=still_cfg,
        iso_gain_map=tuple(iso_entries),
        shutter_presets_us=tuple(shutters),
        wb_presets=wb_presets,
    )

    scenes_sec = _require_dict(scenes_raw.get("scenes"), "scenes")
    if "auto" not in scenes_sec:
        raise ConfigValidationError("scenes.auto is required")
    scenes: dict[str, SceneDefinition] = {}
    for skey, sval in scenes_sec.items():
        sd = _require_dict(sval, f"scenes.{skey}")
        ctrls = _require_dict(sd.get("controls"), f"scenes.{skey}.controls")
        post = sd.get("postprocess", {})
        if not isinstance(post, dict):
            raise ConfigValidationError(f"scenes.{skey}.postprocess must be a mapping")
        scenes[skey] = SceneDefinition(
            key=skey,
            label=_require_str(sd, "label", f"scenes.{skey}"),
            description=_require_str(sd, "description", f"scenes.{skey}"),
            controls=dict(ctrls),
            postprocess=dict(post),
        )

    cal_sec = _require_dict(calibration_raw.get("calibration"), "calibration")
    rc_raw = _require_dict(cal_sec.get("radial_coeffs_rgb"), "calibration.radial_coeffs_rgb")
    radial_coeffs: dict[str, tuple[float, float]] = {}
    for ch in ("r", "g", "b"):
        pair = rc_raw.get(ch)
        if not isinstance(pair, list) or len(pair) != 2:
            raise ConfigValidationError(f"calibration.radial_coeffs_rgb.{ch} must have 2 floats")
        radial_coeffs[ch] = (float(pair[0]), float(pair[1]))
    gs = cal_sec.get("grid_shape")
    if not isinstance(gs, list) or len(gs) != 2 or gs[0] < 2 or gs[1] < 2:
        raise ConfigValidationError("calibration.grid_shape must be [rows>=2, cols>=2]")

    cal_settings = CalibrationSettings(
        enabled=_require_bool(cal_sec, "enabled", "calibration"),
        mode=_require_str(cal_sec, "mode", "calibration", ("radial_plus_grid", "radial", "grid", "off")),
        max_gain=_require_float(cal_sec, "max_gain", 1.0, 3.0, "calibration"),
        strength=_require_float(cal_sec, "strength", 0.0, 1.0, "calibration"),
        radial_coeffs_rgb=radial_coeffs,
        grid_shape=(int(gs[0]), int(gs[1])),
        grid_r=cal_sec.get("grid_r"),
        grid_g=cal_sec.get("grid_g"),
        grid_b=cal_sec.get("grid_b"),
        hot_pixel_mitigation=_require_bool(cal_sec, "hot_pixel_mitigation", "calibration"),
        hot_pixel_threshold_ratio=_require_float(cal_sec, "hot_pixel_threshold_ratio", 2.0, 20.0, "calibration"),
    )

    if presets_raw is None:
        presets_cat = validate_presets_dict({
            "presets": [{"id": "none", "label": "Natural", "short_label": "NATURAL", "group": "Neutral", "group_code": "", "description": "Default"}],
        })
    else:
        presets_cat = validate_presets_dict(presets_raw)

    return RetroCamConfig(
        app=app_settings,
        defaults=defaults_settings,
        sync=sync_settings,
        camera=camera_settings,
        scenes=scenes,
        calibration=cal_settings,
        presets=presets_cat,
        flash=parse_flash_settings(flash_raw),
        phone=phone_settings,
        spi=_parse_spi_settings(app_raw.get("spi")),
    )
