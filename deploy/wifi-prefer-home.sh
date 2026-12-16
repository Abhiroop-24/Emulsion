#!/bin/bash
# Prefer home Wi-Fi over the phone hotspot whenever home is in range.
#
# NetworkManager never leaves a working network on its own, so once the camera is on the
# hotspot it would stay there even back at home. This runs every 20 s (wifi-prefer-home.timer):
# if wlan0 is not on the home profile and the home network is visible with a usable signal,
# it switches. A failed switch backs off for 5 minutes; NetworkManager falls back to the
# hotspot by itself (both profiles autoconnect with unlimited retries).
HOME_CON="${HOME_CON:-Airtel_Kotian}"
MIN_SIGNAL="${MIN_SIGNAL:-30}"
BACKOFF_FILE=/run/wifi-prefer-home.backoff
BACKOFF_SEC=300

active=$(nmcli -t -f NAME,DEVICE con show --active | awk -F: '$2=="wlan0"{print $1}')
[ "$active" = "$HOME_CON" ] && exit 0
if [ -f "$BACKOFF_FILE" ] && [ $(( $(date +%s) - $(stat -c %Y "$BACKOFF_FILE") )) -lt $BACKOFF_SEC ]; then
  exit 0
fi
home_ssid=$(nmcli -g 802-11-wireless.ssid con show "$HOME_CON" 2>/dev/null) || exit 0
signal=$(nmcli -t -f SSID,SIGNAL dev wifi list ifname wlan0 --rescan auto 2>/dev/null \
  | awk -F: -v s="$home_ssid" '$1==s && $2>m {m=$2} END {print m+0}')
[ "$signal" -ge "$MIN_SIGNAL" ] || exit 0

logger -t wifi-prefer-home "home Wi-Fi '$home_ssid' in range (signal $signal) while on '${active:-nothing}': switching"
if nmcli --wait 45 con up "$HOME_CON" >/dev/null 2>&1; then
  rm -f "$BACKOFF_FILE"
  logger -t wifi-prefer-home "now on home Wi-Fi '$home_ssid'"
else
  touch "$BACKOFF_FILE"
  logger -t wifi-prefer-home "could not join '$home_ssid'; NetworkManager falls back, next try in ${BACKOFF_SEC}s"
fi
