from dataclasses import replace
import json
from pathlib import Path
import threading
import time

import pytest

from retrocam.app import RetroCamApp
from retrocam.camera import FakeCameraBackend
from retrocam.config import ConfigValidationError, load_config
from retrocam.config.schema import FlashButton, FlashSettings, parse_flash_settings
from retrocam.display import HeadlessDisplayBackend
from retrocam.flash import (
    ButtonPressDriver,
    FakeLine,
    FiringRecord,
    FlashController,
    GpioLedDriver,
    MockFlashDriver,
    NoFlashDriver,
    install_flash_safety,
)
from retrocam.config.schema import FlashGpioLed
from retrocam.input import FakeInputSource
from retrocam.pipeline import ProcessingWorker
from retrocam.storage import StorageDB, StorageManager

REPO_ROOT = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def test_flash_config_defaults_and_hard_limits() -> None:
    cfg = load_config(REPO_ROOT / "config")
    assert cfg.flash.driver in ("none", "mock", "gpio_led", "button")
    assert cfg.flash.max_on_ms <= 2000 and cfg.flash.min_gap_ms >= 2000
    assert parse_flash_settings(None) == FlashSettings()
    with pytest.raises(ConfigValidationError):
        parse_flash_settings({"flash": {"max_on_ms": 5000}})
    with pytest.raises(ConfigValidationError):
        parse_flash_settings({"flash": {"min_gap_ms": 500}})
    with pytest.raises(ConfigValidationError):
        parse_flash_settings({"flash": {"driver": "laser"}})
    b = parse_flash_settings({"flash": {"driver": "button", "button": {"press_ms": 90, "off_action": "hold"}}})
    assert b.button.press_ms == 90 and b.button.off_action == "hold" and b.button.on_presses == 1


def test_gpio_led_driver_starts_off_and_switches() -> None:
    line = FakeLine()
    line.active = True  # pretend a crash left it on
    d = GpioLedDriver(FlashGpioLed(), line=line)
    assert line.active is False
    d.on()
    assert line.active and d.is_lit
    d.off()
    assert not line.active and not d.is_lit
    d.close()
    assert line.closed and not line.active


def test_button_driver_presses_and_remembers_state_across_crash(tmp_path: Path) -> None:
    state = tmp_path / "flash_state.json"
    cfg = FlashButton(press_ms=80, gap_ms=150, on_presses=2, off_action="press", off_presses=3, settle_ms=150)
    line = FakeLine()
    clk = FakeClock()
    d = ButtonPressDriver(cfg, state, line=line, sleep=clk.sleep)
    d.on()
    presses = [a for _, a in line.writes if a]
    assert len(presses) == 2
    assert clk.slept == [0.08, 0.15, 0.08, 0.15]  # press, gap, press, settle
    assert json.loads(state.read_text())["lit"] is True
    assert line.active is False  # the "button" is never left held

    # Crash: a new process builds a new driver; force_off must press the light off
    line2 = FakeLine()
    d2 = ButtonPressDriver(cfg, state, line=line2, sleep=FakeClock().sleep)
    assert d2.is_lit
    d2.force_off()
    assert sum(1 for _, a in line2.writes if a) == 3
    assert json.loads(state.read_text())["lit"] is False
    # Already off: force_off again does not toggle it back on
    n = len(line2.writes)
    d2.force_off()
    assert sum(1 for _, a in line2.writes[n:] if a) == 0


def test_button_driver_hold_to_switch_off(tmp_path: Path) -> None:
    cfg = FlashButton(off_action="hold", off_hold_ms=1500, settle_ms=0)
    clk = FakeClock()
    d = ButtonPressDriver(cfg, tmp_path / "s.json", line=FakeLine(), sleep=clk.sleep)
    d.on()
    clk.slept.clear()
    d.off()
    assert clk.slept == [1.5]


def test_controller_forces_off_at_start_and_decides_auto() -> None:
    drv = MockFlashDriver()
    drv._lit = True
    ctl = FlashController(FlashSettings(driver="mock", default_mode="auto"), drv)
    assert not drv.is_lit and drv.events[-1][1] == "force_off"
    assert ctl.decide({"Lux": 400.0, "AnalogueGain": 1.5, "DigitalGain": 1.0})[0] is False
    assert ctl.decide({"Lux": 20.0, "AnalogueGain": 1.5})[0] is True
    assert ctl.decide({"AnalogueGain": 4.0, "DigitalGain": 2.0})[0] is True
    ctl.mode = "off"
    assert ctl.decide({"Lux": 1.0})[0] is False
    assert ctl.cycle_mode() == "auto" and ctl.cycle_mode() == "on" and ctl.cycle_mode() == "fill"
    assert FlashController(FlashSettings(), NoFlashDriver()).decide({"Lux": 1.0}) == (False, "no flash fitted")


def test_controller_light_goes_off_even_if_capture_fails_and_keeps_gap() -> None:
    clk = FakeClock()
    drv = MockFlashDriver()
    ctl = FlashController(FlashSettings(driver="mock", default_mode="on"), drv, clock=clk, sleep=clk.sleep)
    rec = FiringRecord(mode="on", fired=False, reason="test")
    with pytest.raises(RuntimeError):
        with ctl.lit(rec):
            assert drv.is_lit
            assert ctl.on_time_left() == pytest.approx(2.0)
            clk.t += 0.9
            assert ctl.on_time_left() == pytest.approx(1.1)
            raise RuntimeError("camera died")
    assert not drv.is_lit and rec.fired and rec.on_ms == pytest.approx(900, abs=1)
    assert ctl.status() == "cooling"
    # Second firing right away must wait out the 2 s gap first
    rec2 = FiringRecord(mode="on", fired=False, reason="test")
    with ctl.lit(rec2):
        pass
    assert rec2.cooldown_wait_ms == pytest.approx(2000, abs=1)


def test_watchdog_cuts_the_light_at_max_on_time() -> None:
    drv = MockFlashDriver()
    ctl = FlashController(FlashSettings(driver="mock", max_on_ms=300), drv)
    assert ctl.max_on_s == pytest.approx(0.3)
    rec = FiringRecord(mode="on", fired=False, reason="test")
    t0 = time.monotonic()
    with ctl.lit(rec):
        while drv.is_lit and time.monotonic() - t0 < 2.0:
            time.sleep(0.01)
        assert not drv.is_lit  # off while the "capture" is still running
    assert rec.watchdog_tripped
    assert 0.25 < time.monotonic() - t0 < 1.0


def test_wait_for_exposure_stops_when_settled() -> None:
    clk = FakeClock()
    ctl = FlashController(FlashSettings(driver="mock"), MockFlashDriver(), clock=clk, sleep=clk.sleep)
    seq = iter([20000, 12000, 9000, 8800, 8900, 8850, 8850, 8850])
    state = {"id": 0, "exp": 33000}

    def get_meta():
        state["id"] += 1
        state["exp"] = next(seq, 8850)
        return state["id"], {"ExposureTime": state["exp"], "AnalogueGain": 1.0}

    waited = ctl.wait_for_exposure(get_meta, budget_s=1.2)
    assert waited < 0.2 and state["id"] == 5  # 9000, 8800, 8900 are within 8%


def test_safety_hook_switches_off_on_thread_crash() -> None:
    import sys

    calls: list[str] = []
    old_sys, old_thr = sys.excepthook, threading.excepthook
    try:
        threading.excepthook = lambda args: None  # keep pytest output clean
        install_flash_safety(lambda: calls.append("off"), request_stop=lambda: calls.append("stop"))
        t = threading.Thread(target=lambda: 1 / 0)
        t.start()
        t.join()
        assert calls == ["off"]
    finally:
        sys.excepthook, threading.excepthook = old_sys, old_thr
        import signal

        for name in ("SIGTERM", "SIGHUP"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_DFL)


def _make_app(tmp_path: Path, mode: str):
    cfg = load_config(REPO_ROOT / "config")
    db = StorageDB(tmp_path / "retrocam.db")
    mgr = StorageManager(db, tmp_path / "DCIM", tmp_path / "thumbs")
    cam = FakeCameraBackend()
    disp = HeadlessDisplayBackend()
    worker = ProcessingWorker(cfg, db)
    drv = MockFlashDriver()
    flash = FlashController(replace(cfg.flash, driver="mock", default_mode=mode), drv)
    app = RetroCamApp(cfg=cfg, camera=cam, display=disp, input_source=FakeInputSource(), db=db,
                      storage_mgr=mgr, worker=worker, shutdown_dry_run=True, flash=flash)
    return app, cam, disp, worker, db, drv


@pytest.mark.parametrize("mode,fires", [("on", True), ("fill", True), ("off", False)])
def test_capture_with_flash_logs_to_sidecar(tmp_path: Path, mode: str, fires: bool) -> None:
    app, cam, disp, worker, db, drv = _make_app(tmp_path, mode)
    cam.start()
    worker.start()
    disp.start()
    canvas = disp.create_canvas()
    try:
        app.step_once(canvas)
        assert app.state.flash_mode == mode
        app._dispatch_action("shutter", None)
        assert app.wait_capture_idle(timeout=10.0)
        assert not drv.is_lit
        assert [e for _, e in drv.events if e in ("on", "off")] == (["on", "off"] if fires else [])
        photos = db.list_photos()
        assert len(photos) == 1
        sidecar = json.loads(Path(photos[0].sidecar_path).read_text(encoding="utf-8"))
        fl = sidecar["camera"]["flash"]
        assert fl["mode"] == mode and fl["fired"] is fires
        if fires:
            assert 0 < fl["on_ms"] <= 2000
    finally:
        app.stop()
        assert not drv.is_lit
