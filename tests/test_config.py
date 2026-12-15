from pathlib import Path
import pytest

from retrocam.config import ConfigValidationError, load_config
from retrocam.config.schema import validate_config_dicts
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = REPO_ROOT / "config"


def test_repo_configs_validate_cleanly() -> None:
    cfg = load_config(CONFIG_DIR)
    assert cfg.app.logical_width == 640
    assert cfg.app.logical_height == 480
    assert cfg.camera.preview.sensor_width == 1296
    assert cfg.camera.preview.sensor_height == 972
    assert cfg.camera.still.width == 2592
    assert cfg.camera.still.height == 1944
    assert "auto" in cfg.scenes
    assert set(cfg.scenes.keys()) >= {
        "auto",
        "portrait",
        "landscape",
        "night",
        "sports",
        "backlight",
        "indoor",
    }


def test_rejects_cropped_1080p_preview_sensor_mode() -> None:
    app_raw = yaml.safe_load((CONFIG_DIR / "app.yaml").read_text())
    cam_raw = yaml.safe_load((CONFIG_DIR / "camera.yaml").read_text())
    scenes_raw = yaml.safe_load((CONFIG_DIR / "scenes.yaml").read_text())
    cal_raw = yaml.safe_load((CONFIG_DIR / "calibration.yaml").read_text())

    cam_raw["camera"]["preview"]["sensor_width"] = 1920
    cam_raw["camera"]["preview"]["sensor_height"] = 1080
    with pytest.raises(ConfigValidationError, match="1080p"):
        validate_config_dicts(app_raw, cam_raw, scenes_raw, cal_raw)


def test_rejects_non_4_3_logical_canvas() -> None:
    app_raw = yaml.safe_load((CONFIG_DIR / "app.yaml").read_text())
    cam_raw = yaml.safe_load((CONFIG_DIR / "camera.yaml").read_text())
    scenes_raw = yaml.safe_load((CONFIG_DIR / "scenes.yaml").read_text())
    cal_raw = yaml.safe_load((CONFIG_DIR / "calibration.yaml").read_text())

    app_raw["app"]["logical_width"] = 800
    app_raw["app"]["logical_height"] = 480
    with pytest.raises(ConfigValidationError, match="4:3"):
        validate_config_dicts(app_raw, cam_raw, scenes_raw, cal_raw)
