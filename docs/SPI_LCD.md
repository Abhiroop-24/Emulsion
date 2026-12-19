# Waveshare 3.5" RPi LCD (A) — 480x320 SPI touch screen

ILI9486 panel + XPT2046/ADS7846 resistive touch on GPIO pins 1–26.
Only Waveshare's device-tree overlay is used: no X11, no fbcp, no `hdmi_cvt`/`display_rotate`,
no auto-login. `vc4-kms-v3d` (needed by the camera) and HDMI are untouched.

## Install / undo

```
bash deploy/spi_lcd_apply.sh     # backs up config.txt + cmdline.txt, copies waveshare35a.dtbo,
                                 # adds dtparam=spi=on + dtoverlay=waveshare35a,rotate=90, installs python3-evdev
sudo reboot
bash deploy/spi_lcd_restore.sh   # removes the overlay lines + dtbo, sets display back to hdmi
sudo reboot
```

`deploy/slimming_restore.sh` also runs the LCD restore when the overlay is present.

## Choosing the screen

`config/app.yaml`, then `sudo systemctl restart retrocam`:

```yaml
app:
  display: "spi"    # "spi" = LCD only | "hdmi" = monitor only | "both" = monitor window + LCD mirror
```

`--display hdmi|spi|both` on the command line overrides it. In `spi` mode the launcher skips cage and
draws straight into the panel's framebuffer (found automatically: `/dev/fb0` without a monitor,
`/dev/fb1` when HDMI is connected).

## Touch calibration

```
sudo systemctl stop retrocam
cd ~/retrocam && PYTHONPATH=src python3 tools/touch_calibrate.py --write
sudo systemctl start retrocam
```

Tap and hold 5 crosses (4 corners + centre), then 4 check crosses. The affine matrix is stored as
`spi.touch_matrix`; it absorbs swapped and inverted axes. First calibration (2026-12-19): fit error
≤ 0.8 px, check error 3.4 / 6.4 / 7.1 px (one check tap missed).

## Layout (480x320)

The HDMI layout, re-spaced for a resistive screen: the 4:3 live view at full height (428x320,
centred, black side bars so the framing is exact), a chip bar along the top (mode, look, zoom,
self-timer, flash, status, settings; 34 px chips, 46 px tap zones) and a 64 px deck along the bottom
(ISO / SHUTTER / EV / WB, histogram, and 52 px Quick, Looks and gallery keys). The shutter floats on
the right edge, centred, with a 96x168 px tap zone. Menus, Looks, gallery and settings use the HDMI
designs. The theme toggle is under Settings → Appearance. No sliders: every value has − / + buttons.

## Speed

Measured live view on the panel (only changed rows are sent, so still screens cost nothing):

| overlay params | SPI clock | panel fps | result |
|---|---|---|---|
| default | 16 MHz | 5–6 | stable |
| `speed=32000000,fps=60` | 32 MHz | ~12 | stable (in use) |
| `speed=62500000,fps=60` | 62.5 MHz | ~20–22 | panel turns white (twice) |

28–35 MHz is the usual safe range for this panel. The Pi's core clock is 500 MHz, so the SPI clocks it
can run are 500 / even divider: 62.5, 50, 41.7, 31.25 MHz; 41.7 MHz has not been tried.

## Notes

- The flash's default `gpio_led.pin: 17` is the LCD's touch interrupt pin: pick another pin if a flash is fitted.
- `tools/spi_screenshot.py out.png /dev/fbN` saves what is on the panel; `tools/spi_test_pattern.py` draws an orientation pattern.
