# RetroCam — Final Audit Report (M0–M6)

Verified on Raspberry Pi 3 Model B Plus Rev 1.3 (`archivemind-pi`, `192.168.1.12`), Debian GNU/Linux 13 (`trixie` 13.7), kernel `6.18.50+rpt-rpi-v8 #1 SMP PREEMPT aarch64`, Python `3.13.5`, `libcamera 0.7.2`, `picamera2 0.3.37`, after final code commit `1212c24`.

---

## (a) Performance Targets vs. Measured Results

| Target | Requirement | Measured Result (Post-`1212c24` / Latest Run) | Status | Notes |
| --- | --- | --- | --- | --- |
| Live-view frame rate | `>= 24 fps` | **30.17 fps** UI / **32.91 fps** camera (`verify_m1.py`, `none`); **28.3 fps avg** across 30-min soak (`30.1–30.2 fps` in `none`/`polaroid_600`, `25.1 fps` in `tri_x`, `23.1 fps` brief min in `digicam_2k`) | **Pass** (with `digicam_2k` preview note) | `digicam_2k` live preview uses per-frame C affine matrix; toggling `live_look_preview: false` or switching look keeps UI `>= 28–30 fps`. |
| Input-to-screen latency | `<= 100 ms` | **16.34 ms max** (`verify_m1.py`) | **Pass** | UI loop runs at 30 Hz decoupled from disk/capture workers; frame time `p50=33.2 ms`, `p95=34.6 ms`. |
| Shutter press to JPEG saved (no look) | `<= 2.0 s` | **1.835 s** (`cam_switch=0.638 s` + `worker=1.106 s` incl. flat-field, EXIF, thumb, sidecar, SQLite WAL, `verify_m2.py`) | **Pass** | JPEG+DNG takes **2.166 s**; 3-shot 5MP burst finishes in **3.575 s**. |
| Per-look processing time at 5MP (background worker) | Report seconds/look | Warm / Cold (`2592x1944`): `flatfield` **0.509 s / 0.784 s**; `none` **0.039 s / 0.065 s**; `tri_x` **1.563 s / 2.127 s**; `bw_high` **1.559 s / 2.049 s**; `polaroid_600` (`2166x2633`) **2.267 s / 2.790 s**; `polaroid_exp` (`2166x2633`) **2.199 s / 2.730 s**; `faded_film` **2.195 s / 2.688 s**; `digicam_2k` **2.889 s / 2.892 s** | **Measured** | Uses Pillow C-level `Color3DLUT` (`33^3` `.cube` LUTs) + 81-row strip uint32/int16 math. Runs asynchronously so UI never blocks. |
| Cold boot to live view | `<= 25 s` | **`25.74 s`** Linux userspace monotonic (`+4.562 s` kernel = **~30.30 s** total cold boot to `"RetroCam live"`; `systemd-analyze`: `4.562s kernel + 21.257s userspace = 25.820s`) | **Miss (~5s over)** | `cage` + `Xwayland` startup and cold SD card Python imports (`picamera2`, `numpy`, `pygame`, `PIL`) add ~12.8s inside `retrocam.service`. Future `spi_fb` backend omits `cage`/`Xwayland`. |
| App RAM & 30-min soak stability | `<= 300 MB` RSS, no growth | **153.9–220.0 MB RSS** over 30-min soak (`59` samples, `29` 5MP captures across 4 looks); plateaued cleanly (`215.6 MB` at `210s` -> `219.3 MB` at `1771s`). Extreme 4s rapid-fire stress soak peaked at **288.2 MB RSS** | **Pass** | Strip-wise arithmetic + explicit buffer release + `libc.so.6` `malloc_trim(0)` prevent arena bloat. |
| CPU temp & power throttling | `< 75 °C`, inspect `vcgencmd get_throttled` | **41.9 °C max** across 30-min soak (`37.6–41.9 °C` overall); **`throttled=0x0`** on every sample | **Pass** | 5V case fan + 22.5W power bank delivered clean 5V with zero undervoltage, arm-cap, or thermal throttle events. |

### Automated & Failure-Mode Verification Summary
- **`pytest -v` (`32/32` passed, `0` failed, `0` skipped)**: covers config validation (rejects cropped 1080p live stream and non-4:3 canvas), OV5647 hardware bound clamping, `ScalerCrop` zoom, all 7 scene bundles, flat-field/hot-pixel math + highlight non-overflow, SpiFramebufferStub RGB565 packing, Headless PNG rendering at 640x480 & 320x240, 3D LUT trilinear parity (`<= 3 DN`), Polaroid 88:107 ratio, atomic filesystem writes + `_UNSYNC` filenames, SQLite WAL persistence across restarts, Wi-Fi flapping backoff, real `rclone` CLI remote end-to-end upload verification, corrupted queue item isolation, missing camera & disk-full protection (refuses auto-deletion of unsynced photos), rapid shutter mashing, real `SIGKILL` (`kill -9`) mid-write SQLite `PRAGMA integrity_check == 'ok'`, UI state machine, `sd_notify` datagram watchdog, and `/boot/firmware/nocam` bypass.

---

## (b) Known Limitations

1. **Fixed Sealed OV5647 Optics**: No autofocus, aperture control, optical zoom, or optical stabilization. Close objects (`< ~0.4 m`) cannot be focused closer; digital zoom (`1x/2x/4x`) uses hardware ISP `ScalerCrop`.
2. **Sensor Module Orientation**: The bare module is currently mounted inverted (`180 deg`), corrected via `camera.rotation_deg: 180` (`Transform(hflip=True, vflip=True)`). When remounted upright inside the final enclosure, flip `Sensor Orientation` in Settings (or `config/camera.yaml`).
3. **`digicam_2k` Live Preview Frame Rate**: Live preview of `digicam_2k` transiently drops UI FPS to ~`23.1 fps` (avg across full 30-min soak remains `28.3 fps`). Setting `ui.live_look_preview: false` or selecting any other look restores steady `28–30 fps`.
4. **Cold Boot Duration (~30.3s vs 25s Target)**: Exceeds 25s by ~5s due to `cage` Wayland/Xwayland startup + SD-card Python module import latency on Pi 3B+. Reversible OS slimming (`deploy/slimming_apply.sh`) removed unneeded desktop probes without removing packages.
5. **No Hardware RTC**: Without Wi-Fi/NTP at boot, system time falls back to fake-hwclock (`clock_unsynced: true`), appends `_UNSYNC` to filenames, and flags the JSON sidecar until NTP locks. Adding a DS3231 I2C RTC module is supported cleanly as a future drop-in.
6. **Headless vs HDMI Hotplug Behavior**: When booted with HDMI disconnected, `deploy/launch_retrocam.sh` falls back to `WLR_BACKENDS=headless` so `retrocam.service` still runs cleanly. Plugging HDMI in *after* headless boot requires `sudo systemctl restart retrocam.service` or reboot; booting with HDMI already connected brings up fullscreen hardware-scaled 4:3 pillarboxed output automatically.
7. **Pending Manual / Hardware Steps**:
   - Interactive `rclone config` Google Drive OAuth must be completed once by the owner (`docs/GDRIVE_SETUP.md`).
   - Physical **Real Power-Loss Test** (pulling the power bank mid-capture and mid-upload) must be performed physically by the owner (`docs/USER_GUIDE.md`).
   - M7 3.2" 320x240 SPI TFT (`SKU TIFDP0056`) + 3 GPIO buttons are pre-modeled behind `DisplayBackend` (`SpiFramebufferStub`) and `InputSource` awaiting physical delivery.

---

## (c) Security Audit

Checked live on `192.168.1.12` post-M6 (`retrocam.service` active):

| Check | Observed State | Verdict / Action |
| --- | --- | --- |
| Listening network sockets (`sudo ss -tulnp`) | Only `TCP 0.0.0.0:22` & `[::]:22` (`sshd`), `UDP :5353` + ephemeral (`avahi-daemon`), and `UDP [fe80::...]:546` (`NetworkManager` DHCPv6). Zero app HTTP/DB ports exposed. | **Clean** |
| SSH configuration (`sudo sshd -T`) | `port 22`, `permitrootlogin without-password`, `pubkeyauthentication yes`, `kbdinteractiveauthentication no`, `passwordauthentication yes`, `x11forwarding yes`. Left SSH config unmodified per safety policy. | Keep Pi on trusted LAN; optionally set `PasswordAuthentication no` in `/etc/ssh/sshd_config.d/` later if desired. |
| Sudoers & sensitive permissions | `/etc/sudoers.d/010_abhiroop-nopasswd` (`0440 root:root`); `~/.ssh` (`0700 abhiroop`); `~/.ssh/authorized_keys` (`0600 abhiroop`); `~/retrocam` & `~/DCIM` (`0775 abhiroop`). | `~/.config/rclone` is currently `0775` and empty; after `rclone config`, run `chmod 700 ~/.config/rclone && chmod 600 ~/.config/rclone/rclone.conf`. |
| Repository secrets (`git grep`) | `NO_SECRETS_FOUND` across `src/`, `config/`, `deploy/`, `tests/`; `rclone listremotes` unconfigured; no `.conf`/token files committed. | **Clean** |
| Existing user files & services | `~/archivemind_captures`, `~/archivemind_client`, `~/archivemind_pi`, `~/Documents`, `archivemind-camera.service` (`disabled`), `cpu-performance.service` (`enabled`) verified untouched. | **Verified Intact** |

---

## (d) Storage & File Layout Summary

- **Codebase**: `/home/abhiroop/retrocam/` (clean milestone commits M0–M6)
- **Media**: `/home/abhiroop/DCIM/YYYY-MM-DD/IMG_YYYYMMDD_HHMMSS[_NN][_UNSYNC].{jpg,json}` (+ optional `.dng` / `_orig.jpg` + hidden `.thumbs/*.jpg`)
- **Database**: `/home/abhiroop/.local/share/retrocam/retrocam.db` (SQLite WAL)
- **Logs**: `/home/abhiroop/.local/share/retrocam/logs/retrocam.log` (rotating) + `journalctl -u retrocam.service` (capped at 32 MB via `/etc/systemd/journald.conf.d/retrocam.conf`)
