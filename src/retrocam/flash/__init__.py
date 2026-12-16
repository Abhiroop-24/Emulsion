"""Flash (continuous light) support: drivers, controller and the crash-safe off hook."""

from retrocam.flash.controller import FiringRecord, FlashController
from retrocam.flash.drivers import (
    ButtonPressDriver,
    FakeLine,
    FlashDriver,
    GpioLedDriver,
    MockFlashDriver,
    NoFlashDriver,
    make_driver,
)
from retrocam.flash.safety import install_flash_safety

__all__ = [
    "ButtonPressDriver",
    "FakeLine",
    "FiringRecord",
    "FlashController",
    "FlashDriver",
    "GpioLedDriver",
    "MockFlashDriver",
    "NoFlashDriver",
    "install_flash_safety",
    "make_driver",
]
