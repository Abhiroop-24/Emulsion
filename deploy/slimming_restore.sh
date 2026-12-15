#!/usr/bin/env bash
set -euo pipefail

echo "=== Restoring original Raspberry Pi OS desktop boot & services ==="
sudo systemctl disable retrocam.service || true
sudo rm -f /etc/systemd/system/retrocam.service
sudo rm -f /etc/systemd/system/lightdm.service.d/nocam.conf
sudo rmdir /etc/systemd/system/lightdm.service.d 2>/dev/null || true
sudo rm -f /etc/systemd/journald.conf.d/retrocam.conf
sudo rm -f /etc/wireplumber/wireplumber.conf.d/90-retrocam-no-camera.conf

if [ -f /etc/plymouth/plymouthd.conf.retrocam.bak ]; then
  sudo mv /etc/plymouth/plymouthd.conf.retrocam.bak /etc/plymouth/plymouthd.conf
fi

for u in glamor-test.service rp1-test.service accounts-daemon.service wayvnc-control.service e2scrub_all.timer; do
  if systemctl list-unit-files "$u" --no-legend | grep -q .; then
    sudo systemctl enable "$u" || true
  fi
done

sudo systemctl daemon-reload
sudo systemctl restart systemd-journald
echo "=== Restored! Reboot to return to stock LightDM desktop ==="
