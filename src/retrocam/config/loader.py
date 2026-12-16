"""YAML config loader with startup validation."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml

from retrocam.config.schema import ConfigValidationError, RetroCamConfig, validate_config_dicts


def _load_yaml_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigValidationError(f"Missing required config file: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ConfigValidationError(f"Config file {path} must parse as a YAML mapping")
    return data


def load_config(config_dir: Path) -> RetroCamConfig:
    """Load and validate all RetroCam YAML config files from config_dir."""
    app_raw = _load_yaml_file(config_dir / "app.yaml")
    camera_raw = _load_yaml_file(config_dir / "camera.yaml")
    scenes_raw = _load_yaml_file(config_dir / "scenes.yaml")
    cal_raw = _load_yaml_file(config_dir / "calibration.yaml")
    presets_path = config_dir / "presets.yaml"
    presets_raw = _load_yaml_file(presets_path) if presets_path.exists() else None
    flash_path = config_dir / "flash.yaml"
    flash_raw = _load_yaml_file(flash_path) if flash_path.exists() else None
    return validate_config_dicts(app_raw, camera_raw, scenes_raw, cal_raw, presets_raw, flash_raw)
