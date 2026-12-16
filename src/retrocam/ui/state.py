"""Explicit UI state machine, preset carousel navigation, and Dark/Light theme state."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import time


class AppScreen(str, Enum):
    LIVE = "live"
    QUICK_MENU = "quick_menu"
    FULL_MENU = "full_menu"
    PRESETS = "presets"
    MANUAL = "manual"
    GALLERY = "gallery"
    PHONE = "phone"
    SETTINGS = "settings"
    CAPTURING = "capturing"
    ERROR = "error"


LOOK_IDS: tuple[str, ...] = (
    "none",
    "instant600_warm",
    "peel_classic",
    "peel_bw_665",
    "expired_instant",
    "classic_400",
    "digicam_2003",
)

LOOK_LABELS: dict[str, str] = {
    "none": "NATURAL",
    "instant600_warm": "600 WARM",
    "peel_classic": "PEEL CLS",
    "peel_bw_665": "B&W 665",
    "expired_instant": "EXP INST",
    "classic_400": "CLSC 400",
    "digicam_2003": "DIGI 03",
}

METERING_LABELS: dict[int, str] = {
    0: "CTR",
    1: "SPOT",
    2: "MTRX",
}

PRESET_GROUPS: tuple[tuple[str, str], ...] = (
    ("FAV", "Favourites"),
    ("ALL", "All"),
    ("A", "Instant"),
    ("B", "B&W"),
    ("C", "Faded"),
    ("D", "Film"),
    ("E", "Digital"),
)

IMAGE_SIZES: tuple[str, ...] = ("5mp", "2mp", "vga")
TIMER_OPTIONS: tuple[int, ...] = (0, 2, 10)
BURST_OPTIONS: tuple[int, ...] = (1, 3, 5)
EV_STEPS: tuple[float, ...] = (-2.0, -1.7, -1.3, -1.0, -0.7, -0.3, 0.0, 0.3, 0.7, 1.0, 1.3, 1.7, 2.0)
KELVIN_STEPS: tuple[int, ...] = (2800, 3200, 3800, 4500, 5200, 5600, 6500, 7500)


@dataclass
class UiState:
    screen: AppScreen = AppScreen.LIVE
    previous_screen: AppScreen = AppScreen.LIVE

    # Modern monochrome theme: "dark" | "light"
    theme_mode: str = "dark"

    # Exposure & camera controls
    mode: str = "auto"  # "auto" | "manual" | "scene"
    scene_key: str = "auto"
    iso: int = 100
    shutter_us: int = 16667
    ev: float = 0.0
    wb_preset: str = "auto"
    wb_kelvin: int | None = None
    metering_mode: int = 0
    zoom: float = 1.0
    mild_sharpen: bool = True
    rotation_deg: int = 180

    # Preset Library & capture options
    look_id: str = "none"
    look_strength: float = 1.0
    frames_enabled: bool = True
    artifacts_enabled: bool = True
    polaroid_frame: bool = True
    pack_counter_enabled: bool = True
    pack_shots_left: int = 8
    pack_capacity: int = 8
    live_look_preview: bool = True
    date_stamp: bool = False
    image_size: str = "5mp"
    save_dng: bool = False
    save_original: bool = False
    timer_sec: int = 0
    burst_count: int = 1
    calibration_enabled: bool = True
    sync_enabled: bool = False

    # Preset Picker Carousel state
    preset_group: str = "ALL"  # FAV | ALL | A | B | C | D | E
    preset_scroll: int = 0
    favorites: list[str] = field(default_factory=lambda: [
        "instant600_warm",
        "peel_classic",
        "peel_bw_665",
        "expired_instant",
        "classic_400",
        "digicam_2003",
    ])

    # Menu navigation indices
    quick_focus: int = 0
    menu_tab: int = 0
    menu_row: int = 0
    manual_dial: int = 0
    settings_row: int = 0
    settings_scroll: int = 0
    confirm_shutdown: bool = False
    power_action: str = "poweroff"  # what the confirm dialog will do: "poweroff" | "restart"

    # Gallery & instant developing reveal animation state
    gallery_index: int = 0
    gallery_page: int = 0
    gallery_fullscreen: bool = False
    gallery_show_info: bool = False
    gallery_confirm_delete: bool = False
    developing_until_mono: float = 0.0
    developing_duration_sec: float = 6.5
    recent_instant_rel_paths: dict[str, float] = field(default_factory=dict)
    # Every photo taken this session: rel_path -> capture time, and -> time its Look render
    # was first seen finished (drives the gallery "developing" fade-in)
    fresh_photos: dict[str, float] = field(default_factory=dict)
    fresh_done: dict[str, float] = field(default_factory=dict)
    developing_count: int = 0
    sync_offline: bool = False

    # Phone gallery (QR screen): link, how many phones were seen in the last 45 s
    phone_url: str = ""
    phone_ip: str = ""
    phone_clients: int = 0
    phone_available: bool = False
    phone_return: AppScreen = AppScreen.SETTINGS

    # Transient capture / overlay / error state
    countdown_active: bool = False
    countdown_end_mono: float = 0.0
    countdown_remaining: int = 0
    burst_remaining: int = 0
    shutter_flash_until: float = 0.0

    # Flash: mode off|auto|on|fill ("none" = no flash fitted, controls hidden);
    # status none|off|ready|firing|cooling, refreshed every frame by the app
    flash_mode: str = "none"
    flash_status: str = "none"
    flash_ready_in: float = 0.0
    processing_pending: int = 0
    toast_message: str | None = None
    toast_until: float = 0.0
    fatal_error: str | None = None
    hover_pos: tuple[int, int] | None = None

    # Live telemetry snapshots
    live_iso: int = 100
    live_shutter_us: int = 16667
    live_fps: float = 0.0

    def transition(self, next_screen: AppScreen) -> None:
        if next_screen != self.screen:
            if self.screen not in (AppScreen.CAPTURING, AppScreen.ERROR):
                self.previous_screen = self.screen
            self.screen = next_screen

    def set_toast(self, message: str, duration_sec: float = 3.0) -> None:
        self.toast_message = message
        self.toast_until = time.monotonic() + duration_sec

    def active_toast(self) -> str | None:
        if self.toast_message and time.monotonic() < self.toast_until:
            return self.toast_message
        return None
