"""Flash command line: force the light off (systemd stop hook), or test-fire it.

    python3 -m retrocam.flash off  [--config DIR]   # used by ExecStopPost; always exits 0
    python3 -m retrocam.flash test [--config DIR]   # one 0.5 s firing, for checking wiring
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m retrocam.flash")
    ap.add_argument("action", choices=("off", "test"))
    ap.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[3] / "config")
    args = ap.parse_args(argv)
    try:
        from retrocam.config import load_config
        from retrocam.flash import FiringRecord, FlashController, make_driver

        cfg = load_config(args.config)
        driver = make_driver(cfg.flash, cfg.app.data_dir)
        # FlashController.__init__ already forces the light off
        ctl = FlashController(cfg.flash, driver)
        if args.action == "test":
            if not ctl.fitted:
                print("No flash driver configured (config/flash.yaml: driver)")
                return 1
            rec = FiringRecord(mode="test", fired=False, reason="cli test")
            with ctl.lit(rec):
                time.sleep(0.5)
            print(f"Fired {driver.name}: on {rec.on_ms:.0f} ms")
        ctl.close()
        if args.action == "off":
            print(f"Flash off ({driver.name})")
    except Exception as exc:  # the stop hook must never fail the unit
        print(f"flash {args.action}: {exc}", file=sys.stderr)
        return 0 if args.action == "off" else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
