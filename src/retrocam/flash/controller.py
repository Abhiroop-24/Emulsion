"""Flash modes, timing limits and the firing sequence.

Modes:
  off   never fires
  auto  fires when the scene is dark (lux estimate or live-view gain)
  on    always fires; auto exposure adapts to the light before the capture
  fill  always fires, but the still keeps the exposure metered *without* the
        light, so it lifts shadows/faces without darkening the background

Limits (enforced here, not only by config): the light is never on for more
than `max_on_ms` (a watchdog timer switches it off even if the capture hangs),
and stays off for at least `min_gap_ms` between firings.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import logging
import threading
import time
from typing import Any, Callable, Iterator

from retrocam.config.schema import FLASH_MODES, FlashSettings
from retrocam.flash.drivers import FlashDriver

log = logging.getLogger("retrocam.flash")

HARD_MAX_ON_S = 2.0
HARD_MIN_GAP_S = 2.0


@dataclass
class FiringRecord:
    mode: str
    fired: bool
    reason: str
    on_ms: float = 0.0
    ae_wait_ms: float = 0.0
    cooldown_wait_ms: float = 0.0
    watchdog_tripped: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        d = {
            "mode": self.mode,
            "fired": self.fired,
            "reason": self.reason,
            "on_ms": round(self.on_ms, 1),
            "ae_wait_ms": round(self.ae_wait_ms, 1),
            "cooldown_wait_ms": round(self.cooldown_wait_ms, 1),
            "watchdog_tripped": self.watchdog_tripped,
        }
        d.update(self.extra)
        return d


class FlashController:
    def __init__(
        self,
        cfg: FlashSettings,
        driver: FlashDriver,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cfg = cfg
        self.driver = driver
        self._clock = clock
        self._sleep = sleep
        self.max_on_s = min(HARD_MAX_ON_S, cfg.max_on_ms / 1000.0)
        self.min_gap_s = max(HARD_MIN_GAP_S, cfg.min_gap_ms / 1000.0)
        self.mode = cfg.default_mode if cfg.default_mode in FLASH_MODES else "auto"
        self._last_off = -1e9
        self._on_since: float | None = None
        self._watchdog: threading.Timer | None = None
        self._lock = threading.RLock()
        self.watchdog_trips = 0
        self.last_record: FiringRecord | None = None
        # Start-up rule: whatever happened before (crash, kill, power cut), the light is off now
        self.driver.force_off()

    # ------------------------------------------------------------------ state

    @property
    def fitted(self) -> bool:
        return self.driver.name != "none"

    @property
    def is_lit(self) -> bool:
        return self.driver.is_lit

    def on_time_left(self) -> float:
        """Seconds until the watchdog cuts the light (0 when it is off)."""
        if self._on_since is None:
            return 0.0
        return max(0.0, self._on_since + self.max_on_s - self._clock())

    def ready_in(self) -> float:
        return max(0.0, self._last_off + self.min_gap_s - self._clock())

    def status(self) -> str:
        """One word for the UI: none | off | firing | cooling | ready."""
        if not self.fitted:
            return "none"
        if self.driver.is_lit:
            return "firing"
        if self.mode == "off":
            return "off"
        if self.ready_in() > 0.0:
            return "cooling"
        return "ready"

    def cycle_mode(self, step: int = 1) -> str:
        i = FLASH_MODES.index(self.mode) if self.mode in FLASH_MODES else 0
        self.mode = FLASH_MODES[(i + step) % len(FLASH_MODES)]
        return self.mode

    def decide(self, preview_meta: dict[str, Any] | None) -> tuple[bool, str]:
        """Should this shot fire, and why (logged in the sidecar)."""
        if not self.fitted:
            return False, "no flash fitted"
        if self.mode == "off":
            return False, "mode off"
        if self.mode in ("on", "fill"):
            return True, f"mode {self.mode}"
        meta = preview_meta or {}
        lux = meta.get("Lux")
        gain = float(meta.get("AnalogueGain", 1.0)) * float(meta.get("DigitalGain", 1.0))
        if lux is not None and float(lux) < self.cfg.auto_lux_below:
            return True, f"auto: lux {float(lux):.0f} < {self.cfg.auto_lux_below:.0f}"
        if gain >= self.cfg.auto_gain_above:
            return True, f"auto: gain {gain:.1f} >= {self.cfg.auto_gain_above:.1f}"
        return False, f"auto: bright enough (lux {float(lux or 0):.0f}, gain {gain:.1f})"

    # ------------------------------------------------------------------ firing

    def _watchdog_fire(self) -> None:
        with self._lock:
            if self.driver.is_lit or self._on_since is not None:
                self.watchdog_trips += 1
                log.warning("Flash on for %.1f s: watchdog switching it off", self.max_on_s)
                self.driver.force_off()
                self._mark_off()

    def _mark_off(self) -> None:
        if self._on_since is not None:
            self._last_off = self._clock()
            self._on_since = None

    def off(self) -> None:
        """Switch off now (safe from any thread, any number of times)."""
        with self._lock:
            if self._watchdog is not None:
                self._watchdog.cancel()
                self._watchdog = None
            self.driver.off()
            self._mark_off()

    @contextmanager
    def lit(self, record: FiringRecord) -> Iterator[FiringRecord]:
        """Light on for the body of the `with`, off afterwards no matter what.

        Waits out the minimum gap first. The watchdog cuts the light at
        `max_on_s` even if the body is still running.
        """
        wait = self.ready_in()
        if wait > 0:
            record.cooldown_wait_ms = wait * 1000.0
            self._sleep(wait)
        with self._lock:
            self._watchdog = threading.Timer(self.max_on_s, self._watchdog_fire)
            self._watchdog.daemon = True
            self._on_since = self._clock()
            t_on = self._on_since
            self._watchdog.start()
            self.driver.on()
        trips_before = self.watchdog_trips
        try:
            yield record
        finally:
            self.off()
            record.fired = True
            record.on_ms = (self._clock() - t_on) * 1000.0
            record.watchdog_tripped = self.watchdog_trips > trips_before
            self.last_record = record

    def wait_for_exposure(
        self,
        get_meta: Callable[[], tuple[int, dict[str, Any]] | None],
        budget_s: float,
    ) -> float:
        """Wait until live-view exposure stops changing after the light came on.

        `get_meta` returns (frame_id, metadata) of the newest preview frame.
        Settled = three new frames in a row within 8% of each other, after at
        least three frames under the light. Returns the time waited (s).
        """
        t0 = self._clock()
        deadline = t0 + max(0.0, budget_s)
        seen_id = None
        totals: list[float] = []
        while self._clock() < deadline:
            pkt = get_meta()
            if pkt is not None and pkt[0] != seen_id:
                seen_id = pkt[0]
                md = pkt[1]
                totals.append(
                    float(md.get("ExposureTime", 0)) * float(md.get("AnalogueGain", 1.0)) * float(md.get("DigitalGain", 1.0))
                )
                if len(totals) >= 4:
                    last = totals[-3:]
                    hi, lo = max(last), min(last)
                    if hi <= 0 or (hi - lo) / hi <= 0.08:
                        break
            self._sleep(0.015)
        return self._clock() - t0

    def close(self) -> None:
        self.off()
        try:
            self.driver.close()
        except Exception as exc:  # never let shutdown fail on the light
            log.warning("Flash driver close failed: %s", exc)
