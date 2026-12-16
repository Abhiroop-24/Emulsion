"""Capture an A/B set of unprocessed stills on the Pi for noise and highlight tests.

Stop the retrocam service first (the camera can only be opened once).
Exposure and white balance are metered once, then locked, so every frame in
the set differs only in the ISP setting under test.

    python3 tools/noise_ab_capture.py OUT_DIR
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import numpy as np
from PIL import Image


def main() -> None:
    from libcamera import Transform  # type: ignore
    from picamera2 import Picamera2  # type: ignore

    out = Path(sys.argv[1] if len(sys.argv) > 1 else "noise_ab")
    out.mkdir(parents=True, exist_ok=True)
    cam = Picamera2()
    cfg = cam.create_still_configuration(
        main={"size": (2592, 1944), "format": "BGR888"},
        raw={"size": (2592, 1944)},
        buffer_count=1,
        transform=Transform(hflip=1, vflip=1),
    )
    cam.configure(cfg)
    cam.set_controls({"AeEnable": True, "AwbEnable": True, "NoiseReductionMode": 2})
    cam.start()
    time.sleep(2.5)
    meta = cam.capture_metadata()
    exp = int(meta["ExposureTime"])
    gain = float(meta["AnalogueGain"])
    cg = tuple(meta["ColourGains"])
    print(f"metered: exposure={exp}us gain={gain:.3f} colour_gains={cg}")
    locked = {"AeEnable": False, "AwbEnable": False, "ExposureTime": exp, "AnalogueGain": gain, "ColourGains": cg}

    variants = [
        ("nr0_off", {"NoiseReductionMode": 0, "Sharpness": 1.0}),
        ("nr1_fast", {"NoiseReductionMode": 1, "Sharpness": 1.0}),
        ("nr2_hq", {"NoiseReductionMode": 2, "Sharpness": 1.0}),
        ("nr2_hq_sharp125", {"NoiseReductionMode": 2, "Sharpness": 1.25}),
        ("nr2_hq_sharp0", {"NoiseReductionMode": 2, "Sharpness": 0.0}),
        ("nr2_hq_ev-0.7", {"NoiseReductionMode": 2, "Sharpness": 0.0, "ExposureTime": int(exp / 1.625)}),
    ]
    report = {"metered": {"exposure_us": exp, "analogue_gain": gain, "colour_gains": cg}, "frames": {}}
    for name, ctl in variants:
        cam.set_controls({**locked, **ctl})
        time.sleep(0.8)  # let the controls reach the sensor (several frames)
        req = cam.capture_request(flush=True)
        try:
            arr = np.ascontiguousarray(req.make_array("main")[..., :3])
            md = req.get_metadata()
            if name == "nr2_hq":
                req.save_dng(str(out / f"{name}.dng"))
        finally:
            req.release()
        Image.fromarray(arr).save(out / f"{name}.png", compress_level=1)
        report["frames"][name] = {
            "controls": ctl,
            "exposure_us": md.get("ExposureTime"),
            "analogue_gain": md.get("AnalogueGain"),
            "digital_gain": md.get("DigitalGain"),
            "colour_gains": md.get("ColourGains"),
            "lux": md.get("Lux"),
        }
        print(name, report["frames"][name])
    cam.stop()
    cam.close()
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
