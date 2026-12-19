#!/usr/bin/env bash
# Undo deploy/spi_lcd_apply.sh: remove the Waveshare 3.5" LCD overlay and go back to HDMI only.
# (The exact pre-LCD files are also kept as /boot/firmware/config.txt.bak-<timestamp>.)
set -euo pipefail

CONFIG=/boot/firmware/config.txt
REPO_DIR="${REPO_DIR:-/home/abhiroop/retrocam}"

sudo cp -a "$CONFIG" "$CONFIG.before-lcd-restore-$(date +%Y%m%d-%H%M%S)"
sudo sed -i -e '/^# Waveshare 3.5" LCD (A) - RetroCam$/d' -e '/^dtoverlay=waveshare35a/d' "$CONFIG"
# dtparam=spi=on was commented out originally; turn it back off
sudo sed -i 's/^dtparam=spi=on$/#dtparam=spi=on/' "$CONFIG"
sudo rm -f /boot/firmware/overlays/waveshare35a.dtbo

# the app back on HDMI (display: spi would find no panel after the reboot)
if [ -f "$REPO_DIR/config/app.yaml" ]; then
  sed -i 's/^\(\s*display:\s*\)"\(spi\|both\)"/\1"hdmi"/' "$REPO_DIR/config/app.yaml"
fi
echo "LCD overlay removed. Optional: sudo apt-get remove python3-evdev. Reboot to finish."
