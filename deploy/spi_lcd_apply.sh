#!/usr/bin/env bash
# Waveshare 3.5inch RPi LCD (A) (ILI9486 480x320 + ADS7846 touch) for RetroCam.
# Minimal: only Waveshare's device-tree overlay. No hdmi_cvt/hdmi_mode/display_rotate,
# no X11, no fbcp, no auto-login; vc4-kms-v3d (camera) and HDMI are left as they are.
# Undo: deploy/spi_lcd_restore.sh
set -euo pipefail

CONFIG=/boot/firmware/config.txt
OVERLAY_LINE='dtoverlay=waveshare35a,rotate=90,speed=32000000,fps=60'   # ~12 fps; 62.5 MHz turns the panel white (docs/SPI_LCD.md)
DTBO_SHA256=4e879f464dd97387282e68de9ab66b9cc85627fb0b02618ca44cc0a94644ee7d

TS="$(date +%Y%m%d-%H%M%S)"
sudo cp -a "$CONFIG" "$CONFIG.bak-$TS"
sudo cp -a /boot/firmware/cmdline.txt "/boot/firmware/cmdline.txt.bak-$TS"
echo "Backed up config.txt and cmdline.txt as *.bak-$TS"

if [ ! -f /boot/firmware/overlays/waveshare35a.dtbo ]; then
  TMP="$(mktemp -d)"
  wget -q -O "$TMP/Waveshare35a.zip" https://files.waveshare.com/wiki/common/Waveshare35a.zip
  unzip -q -o "$TMP/Waveshare35a.zip" -d "$TMP"
  echo "$DTBO_SHA256  $TMP/waveshare35a.dtbo" | sha256sum -c -
  sudo cp "$TMP/waveshare35a.dtbo" /boot/firmware/overlays/
  rm -rf "$TMP"
fi

if ! grep -q '^dtoverlay=waveshare35a' "$CONFIG"; then
  printf '\n# Waveshare 3.5" LCD (A) - RetroCam\ndtparam=spi=on\n%s\n' "$OVERLAY_LINE" | sudo tee -a "$CONFIG" >/dev/null
else
  sudo sed -i "s/^dtoverlay=waveshare35a.*/$OVERLAY_LINE/" "$CONFIG"
fi

sudo apt-get install -y python3-evdev
echo "Done. Reboot, then set app.display in config/app.yaml (hdmi | spi | both)"
echo "and calibrate touch: sudo systemctl stop retrocam; PYTHONPATH=src python3 tools/touch_calibrate.py --write"
