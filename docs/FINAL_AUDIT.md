# RetroCam — Final Audit Report

Verified on Raspberry Pi 3 Model B Plus Rev 1.3 (`archivemind-pi`, `192.168.1.12`), Debian GNU/Linux 13 (`trixie` 13.7), kernel `6.18.50+rpt-rpi-v8 #1 SMP PREEMPT aarch64`, Python `3.13.5`, `libcamera 0.7.2`, `picamera2 0.3.37`.

---

## (a) Performance Targets vs. Measured Results

| Target | Requirement | Measured Result | Status | Notes |
| --- | --- | --- | --- | --- |
| Live-view frame rate | `>= 24 fps` | **30.17 fps** UI / **32.91 fps** camera (`verify_m1.py`, `none`); **28.3 fps avg** across 30-min soak (`1212c24`). Upgraded `214x160` pre-blended `13^3` 3D LUT live preview takes **6.30–6.34 ms/frame** (LUT presets) and **11.06–11.20 ms/frame** (Digicam/Flash procedural) before SDL smoothscale | **Pass** | Keeps UI `>= 28–30 fps` inside 33.3 ms frame budget with live preset previews enabled. |
| Input-to-screen latency | `<= 100 ms` | **16.34 ms max** (`verify_m1.py`, `p50=33.2 ms` UI loop) | **Pass** | Decoupled from camera & disk/processing threads. |
| Shutter press to JPEG saved (no look) | `<= 2.0 s` | **1.835 s** (`cam_switch=0.638 s` + `worker=1.106 s` incl. flat-field, EXIF, thumb, sidecar, SQLite WAL, `verify_m2.py`) | **Pass** | JPEG+DNG takes **2.166 s**; 3-shot 5MP burst finishes in **3.575 s**. |
| Cold boot to live view | `<= 25 s` | **`25.74 s`** Linux userspace monotonic (`+4.562 s` kernel = **~30.30 s** total cold boot to `"RetroCam live"`; `systemd-analyze`: `4.562s kernel + 21.257s userspace = 25.820s`) | **Miss (~5s over)** | `cage` + `Xwayland` startup and cold SD card Python imports add ~12.8s inside `retrocam.service`. Future `spi_fb` omits `cage`/`Xwayland`. |
| App RAM & 30-min soak stability | `<= 300 MB` RSS, no growth | **153.9–220.0 MB RSS** over 30-min M6 soak (`59` samples, `29` captures, `215.6 MB` at `210s` -> `219.3 MB` at `1771s`); **288.2 MB** peak during 4s stress burst. Post-upgrade 22-preset 5MP benchmark peaked at **229.5 MB HWM** (`63.6–98.6 MB` RSS steady) | **Pass** | 81-row striped uint32/int16 math + `malloc_trim(0)` prevent heap bloat. |
| CPU temp & power throttling | `< 75 °C`, inspect `vcgencmd get_throttled` | **41.9 °C max** across 30-min soak (`37.6–41.9 °C`, post-bench `40.8 °C`); **`throttled=0x0`** throughout | **Pass** | 5V fan + 22.5W power bank delivered clean voltage with zero throttle flags. |

### 5MP (`2592x1944`) Preset Benchmark Summary (Pi 3B+, Background Worker)

All presets run asynchronously via `ProcessingWorker` so live view remains uninterrupted. Representative timed results across Groups A–E:

| Preset | Group | Output Size | Time (s) | Highlights / Layers Active |
| --- | --- | --- | ---: | --- |
| `none` (`Natural`) | Neutral | `2592x1944` | **0.103 s** | Calibrated sensor passthrough |
| `instant600` (`Instant 600`) | A. Instant Colour | `2166x2633` | **4.965 s** | `13^3` LUT + tone + grain + chemistry + `square_classic` |
| `instant600_warm` (`Instant 600 Warm`) | A. Instant Colour | `2166x2633` | **4.904 s** | `13^3` LUT + warm fade + bloom + chemistry + `cream` card |
| `instant_sx_dream` (`Instant SX Dream`) | A. Instant Colour | `2166x2633` | **5.697 s** | Pastel LUT + softness + heavy bloom + leak + `cream` card |
| `time_zero_exp` (`Time-Zero Expired`) | A. Instant Colour | `2166x2633` | **6.218 s** | Expired LUT + halation + reticulation + edge chemistry + `aged` card |
| `peel_classic` (`Peel Classic`) | A. Instant Colour | `1692x2697` | **4.809 s** | Pro peel LUT + grain + `mini_portrait` (`54:86`, `3:4` crop) |
| `pack_690` (`Pack 690`) | A. Instant Colour | `2828x2251` | **5.050 s** | Pro vivid LUT + `wide_landscape` (`108:86` card) |
| `instant_slide` (`Instant Slide`) | A. Instant Colour | `2166x2633` | **4.028 s** | Additive slide LUT + halation + `black` square card |
| `peel_bw_665` (`Peel B&W 665`) | B. Instant B&W | `1692x2697` | **4.061 s** | Mono instant LUT + mono grain + chemistry + `mini_portrait` |
| `hi_iso_mono` (`Hi-ISO Mono`) | B. Instant B&W | `2828x2251` | **2.947 s** | High-contrast B&W LUT + `2.2px` gritty grain + `wide_landscape` |
| `expired_instant` (`Expired Instant`) | C. Expired/Faded | `2166x2633` | **6.235 s** | CC BY-SA expired LUT + fade/leak/reticulation + `aged` card |
| `expired_fade` (`Expired Fade`) | C. Expired/Faded | `1692x2697` | **5.024 s** | Procedural fade + teal/warm split + leak + `mini_portrait` |
| `faded_analog` (`Faded Analog`) | C. Expired/Faded | `2592x1944` | **4.026 s** | Consumer fade LUT + halation + grain (unframed) |
| `classic_400` (`Classic 400`) | D. 35mm / Film | `2592x2286` | **2.078 s** | Monochrome film LUT + grain + `sprocket_35mm` border |
| `fine_grain_400` (`Fine Grain 400`) | D. 35mm / Film | `2592x2286` | **2.056 s** | Tabular-grain B&W LUT + `sprocket_35mm` border |
| `ortho_25` (`Ortho 25`) | D. 35mm / Film | `2592x1944` | **2.050 s** | Orthochromatic LUT + `1.0px` ultra-fine grain |
| `infrared_mono` (`Infrared Mono`) | D. 35mm / Film | `2592x2286` | **3.099 s** | IR B&W LUT + bloom + halation + `sprocket_35mm` |
| `warm_portrait_400` (`Warm Portrait 400`) | D. 35mm / Film | `2592x1944` | **3.111 s** | Negative portrait LUT + halation + warm grain |
| `punchy_slide_50` (`Punchy Slide 50`) | D. 35mm / Film | `2592x1944` | **3.105 s** | High-chroma slide LUT + halation |
| `digicam_2003` (`Digicam 2003`) | E. Procedural Only | `1600x1200` | **1.511 s** | Downscale 2MP + CA fringe + blown bloom + `q=70` JPEG + LED date |
| `disposable_flash` (`Disposable Flash`) | E. Procedural Only | `1692x2697` | **3.240 s** | Radial flash center boost + steep vignette + halation + `mini_portrait` |
| `y2k_compact` (`Y2K Compact`) | E. Procedural Only | `1600x1200` | **1.789 s** | Optical softness `0.9px` + cool whites + subtle CA |

*(Disabling **Film Frames** or **Grain/Leaks/Chem** in Preset Carousel reduces heavy instant presets down to ~`1.5–2.2s`.)*

### Automated & Failure-Mode Verification
- **`pytest -v` (`32 / 32` passed, `0` failed, `0` skipped)**: covers all 36 presets loading/validation, neutral UI label enforcement (zero leaked brand trademarks), CC BY-SA `13^3` LUT trilinear parity (`<= 3 DN`), deterministic per-photo seed reproducibility, all 5 frame aspect styles, `< 16 ms` live preview speed, Dark/Light UI modes + Preset Carousel + 26 headless PNG screenshots (`640x480` & `320x240`), config validation, OV5647 hardware bound clamping, atomic storage, SQLite WAL `SIGKILL` recovery, real `rclone` sync failure tests, watchdog `sd_notify`, and `/boot/firmware/nocam`.

---

## (b) Known Limitations

1. **Fixed Sealed OV5647 Optics**: No autofocus, aperture control, optical zoom, or optical stabilization (`camera.rotation_deg: 180` flips current inverted mount cleanly).
2. **Cold Boot Duration (~30.3s vs 25s Target)**: Exceeds 25s by ~5s due to `cage` + `Xwayland` startup and cold SD card Python imports; `spi_fb` removes `cage`/`Xwayland`.
3. **HDMI Hotplug**: When HDMI is unplugged at boot, `deploy/launch_retrocam.sh` starts `cage` with `WLR_BACKENDS=headless`. Plug HDMI in before powering on (or run `sudo systemctl restart retrocam.service` after plugging in) to output to the monitor.
4. **No Hardware RTC**: Falls back to `_UNSYNC` filename/sidecar flag until Wi-Fi NTP syncs (`DS3231` hook ready in `system/power.py`).
5. **Licensing Exclusions**: G'MIC's `Others` pack, Stuart Sowerby's `Fuji XTrans III`, and Juan Melara's `Print Films` had unclear or non-CC licenses and were excluded per `CREDITS.md` (Group C fades use cleared Pat David CC BY-SA 4.0 LUTs + original procedural RetroCam DSP).
6. **Pending Manual / Hardware Steps**: Interactive `rclone config` OAuth (`docs/GDRIVE_SETUP.md`), physical **Real Power-Loss Test** (`docs/USER_GUIDE.md`), and M7 3.2" SPI TFT (`SKU TIFDP0056`) integration on hardware arrival.

---

## (c) Security Audit

Checked live on `192.168.1.12`:
- **Open Ports (`sudo ss -tulnp`)**: Only `TCP :22` (`sshd`), `UDP :5353` (`avahi-daemon`), and `UDP :546` (`NetworkManager` DHCPv6). Zero app HTTP or DB ports open.
- **SSH (`sudo sshd -T`)**: `port 22`, `permitrootlogin without-password`, `pubkeyauthentication yes`, `kbdinteractiveauthentication no`, `passwordauthentication yes` (left unmodified per SSH rule).
- **Permissions & Secrets**: `/etc/sudoers.d/010_abhiroop-nopasswd` (`0440 root:root`), `~/.ssh` (`0700`), `authorized_keys` (`0600`), `git grep` secret scan found **0 secrets**, `~/.config/rclone` empty (run `chmod 700 ~/.config/rclone && chmod 600 ~/.config/rclone/rclone.conf` after OAuth). Existing `~/archivemind_*`, `~/Documents`, and pre-existing services remain untouched.
