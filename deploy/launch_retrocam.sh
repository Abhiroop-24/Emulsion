#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/home/abhiroop/retrocam"
export PYTHONPATH="${REPO_DIR}/src"
export PYTHONUNBUFFERED="1"

if [ -e /boot/firmware/nocam ]; then
  echo "RetroCam disabled via /boot/firmware/nocam"
  exit 0
fi

# Dedicated isolated runtime dir for Wayland socket (never clashes with desktop sockets)
UID_NUM="$(id -u)"
export XDG_RUNTIME_DIR="/tmp/retrocam-runtime-${UID_NUM}"
mkdir -p "${XDG_RUNTIME_DIR}"
chmod 700 "${XDG_RUNTIME_DIR}"
rm -f "${XDG_RUNTIME_DIR}"/wayland-*

# display: "spi" -> the Waveshare 3.5" LCD only: draw straight into its framebuffer,
# no compositor (cage) and no SDL window. "hdmi" and "both" go through cage below.
if grep -qE '^\s*display:\s*"?spi"?(\s|#|$)' "${REPO_DIR}/config/app.yaml" \
   || grep -qE '^\s*display_backend:\s*"?spi_fb"?' "${REPO_DIR}/config/app.yaml"; then
  export SDL_VIDEODRIVER="dummy"
  exec /usr/bin/python3 -m retrocam.main --config "${REPO_DIR}/config"
fi

# Check whether any DRM HDMI connector is currently connected
HDMI_CONNECTED=0
for st in /sys/class/drm/card*-HDMI-*/status; do
  if [ -r "${st}" ] && grep -qx "connected" "${st}"; then
    HDMI_CONNECTED=1
    break
  fi
done

export SDL_VIDEODRIVER="wayland"
if [ "${HDMI_CONNECTED}" -eq 1 ]; then
  exec /usr/bin/cage -d -s -- /usr/bin/python3 -m retrocam.main --config "${REPO_DIR}/config"
else
  # Safe headless compositor fallback if monitor is unplugged
  export WLR_BACKENDS="headless"
  export WLR_LIBINPUT_NO_DEVICES="1"
  exec /usr/bin/cage -d -s -- /usr/bin/python3 -m retrocam.main --config "${REPO_DIR}/config"
fi
