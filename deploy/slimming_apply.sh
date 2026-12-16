#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/home/abhiroop/retrocam"
LOG_DIR="${REPO_DIR}/deploy"

echo "=== Saving pre-slimming enabled units snapshot ==="
systemctl list-unit-files --state=enabled --no-pager > "${LOG_DIR}/enabled_units_before.txt"

echo "=== Installing retrocam.service & lightdm nocam gate ==="
sudo install -m 0644 "${REPO_DIR}/deploy/retrocam.service" /etc/systemd/system/retrocam.service
sudo mkdir -p /etc/systemd/system/lightdm.service.d
sudo install -m 0644 "${REPO_DIR}/deploy/lightdm-nocam.conf" /etc/systemd/system/lightdm.service.d/nocam.conf

echo "=== Bounding journald SD writes ==="
sudo mkdir -p /etc/systemd/journald.conf.d
sudo install -m 0644 "${REPO_DIR}/deploy/journald-retrocam.conf" /etc/systemd/journald.conf.d/retrocam.conf
sudo systemctl restart systemd-journald

echo "=== Stopping PipeWire/WirePlumber from probing the camera on login ==="
sudo mkdir -p /etc/wireplumber/wireplumber.conf.d
sudo install -m 0644 "${REPO_DIR}/deploy/wireplumber-no-camera.conf" /etc/wireplumber/wireplumber.conf.d/90-retrocam-no-camera.conf

echo "=== Installing monochrome RetroCam Plymouth boot splash ==="
if [ -f /etc/plymouth/plymouthd.conf ] && [ ! -f /etc/plymouth/plymouthd.conf.retrocam.bak ]; then
  sudo cp /etc/plymouth/plymouthd.conf /etc/plymouth/plymouthd.conf.retrocam.bak
fi
sudo python3 "${REPO_DIR}/deploy/build_plymouth_theme.py"
sudo tee /etc/plymouth/plymouthd.conf >/dev/null << 'EOF'
[Daemon]
Theme=retrocam
ShowDelay=0
EOF

echo "=== Disabling unneeded desktop/probe services (SSH/Wi-Fi/Avahi/BT/Camera kept) ==="
DISABLED_UNITS=(
  "glamor-test.service"
  "rp1-test.service"
  "accounts-daemon.service"
  "wayvnc-control.service"
  "e2scrub_all.timer"
  # boot-speed pass (approved 2026-12-16): not needed on the camera
  "udisks2.service"          # USB auto-mount (2.5 s at boot)
  "bluetooth.service"
  "nfs-client.target"        # network file shares
  "man-db.timer"
  "e2scrub_reap.service"
  "keyboard-setup.service"   # no keyboard on the camera
  "console-setup.service"
)
# static units cannot be disabled, only masked
MASKED_UNITS=(
  "alsa-restore.service"     # no audio
)
printf "%s\n" "${DISABLED_UNITS[@]}" > "${LOG_DIR}/disabled_units.txt"
printf "masked: %s\n" "${MASKED_UNITS[@]}" >> "${LOG_DIR}/disabled_units.txt"
for u in "${DISABLED_UNITS[@]}"; do
  if systemctl list-unit-files "$u" --no-legend | grep -q .; then
    sudo systemctl disable --now "$u" || true
  fi
done
for u in "${MASKED_UNITS[@]}"; do
  sudo systemctl mask --now "$u" || true
done

sudo systemctl daemon-reload
sudo systemctl enable seatd.service
sudo systemctl enable retrocam.service
echo "=== Slimming & boot kiosk setup applied cleanly ==="
