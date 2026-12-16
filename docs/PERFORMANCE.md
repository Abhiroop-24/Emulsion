# Performance and boot (measured)

Raspberry Pi 3 Model B+, kernel 6.18, arm 1500 MHz (performance governor), 2 MP photos,
measured on 16 Dec 2026 with no screen attached, so cage ran its headless backend.

| What | Measured | How |
|---|---|---|
| Kernel start → live view | 25.0–25.1 s (was 27.4–28.1 s) | 2 reboots, `Live view up` log line (CLOCK_BOOTTIME) |
| Reboot command → live view | 37–38 s (was 39–42 s) | includes shutdown and firmware; timed from another machine |
| Service restart → live view | 1.3–1.5 s after the app starts | crash, hang and `systemctl restart` tests |
| Live view | camera 30 fps, UI 29–30 fps (27 fps with a Look previewed live) | `Live stats` log line, once a minute |
| Shutter → saved JPEG | 2.9–3.4 s (any Look) | real app, remote shutter (SIGUSR1), live view running |
| Shutter → final (Instant 600) | 7.3–7.9 s | Look renders in the background at low priority |
| Idle CPU temperature | 38–40 °C, no throttling | `vcgencmd measure_temp`, live view idle, room temperature |
| Python CPU, live view idle | ~58 % of one core | `top` |

The app logs these itself (`journalctl -u retrocam | grep -E "Live view up|Live stats|Saved IMG|Rendered IMG"`),
and each sidecar's `render` block records `shutter_to_saved_sec` and `shutter_to_final_sec`.

To press the shutter over SSH: `pkill -USR1 -f '^/usr/bin/python3 -m retrocam.main'`
(match that exact pattern: a looser one also hits `cage`, which exits on SIGUSR1).

Boot gains came in two steps: skipping pygame's `pkg_resources` import (27.4–28.1 s → 26.2–26.7 s),
then disabling services the camera doesn't use (→ 25.0–25.1 s; RAM in use 350 → 309 MB):
`udisks2`, `bluetooth`, `nfs-client.target`, `man-db.timer`, `e2scrub_reap`, `keyboard-setup`,
`console-setup`, and `alsa-restore` (masked). `deploy/slimming_apply.sh` applies this and
`deploy/slimming_restore.sh` undoes it.

## Where boot time goes (before the service pass)

| Phase | Time |
|---|---|
| Kernel + system services until `retrocam.service` starts | 0 → 12.6 s |
| Launch script → cage running | 1.7 s |
| cage graphics (EGL/Mesa) set-up | 4.6 s |
| Python start (imports, config, DB) | 4.0 s (was 5.4 s: pygame's `pkg_resources` import skipped) |
| Camera start → first frame on screen | 3.7 s |

## Robustness (tested on the Pi)

- **Crash** (`kill -9` on Python): systemd restarts the service, the flash-off hook runs,
  and the live view is back 1.5 s after the app restarts.
- **Hang** (`kill -STOP`): the 25 s watchdog kills and restarts the service; the live view
  is back 29 s after the freeze.
- **Stop/restart** (SIGTERM): clean shutdown in about 1 s; the flash is forced off.
- **Shutdown from the UI:** Settings → Safe power off → Power off runs `sync`, then `sudo -n systemctl poweroff`
  (allowed by the Pi's sudoers). Not run in testing, because the Pi would need its power cycled to come back.
