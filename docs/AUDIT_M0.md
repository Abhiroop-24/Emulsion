# Milestone 0 Environment Audit & Benchmark Spike

Measured directly on `archivemind-pi` (`192.168.1.12`) before creating `~/retrocam` or modifying services.

## 1. Hardware, OS, and Storage

| Item | Observed Value |
| --- | --- |
| Hardware | Raspberry Pi 3 Model B Plus Rev 1.3 (`aarch64`) |
| OS / Kernel | Debian GNU/Linux 13 (`trixie` 13.7), `6.18.50+rpt-rpi-v8 #1 SMP PREEMPT` |
| RAM / Swap | 905 MB total (`260 MB` used, `644 MB` available); 904 MB swap (`zram0` + `loop0` `rpi-swap`) |
| Disk | `/` (`/dev/mmcblk0p2` ext4): 29 GB total, 5.8 GB used, 22 GB free (21%); `/boot/firmware` (`vfat`): 505 MB, 88 MB used |
| Boot Timing | `4.576s` kernel + `15.199s` userspace = `19.775s`; `graphical.target` at `15.137s` |
| Power / Thermal (baseline) | `throttled=0x0`, `volt=1.3938V`, `temp=37.6'C` idle (`39.2-39.7'C` during camera bench) |
| `/boot/firmware/config.txt` | Already includes `arm_freq=1500`, `core_freq=500`, `over_voltage=2`, `dtoverlay=vc4-kms-v3d`, `camera_auto_detect=1`, `arm_64bit=1`, `avoid_warnings=2` |

## 2. Existing User Files & Services (Untouched)

- `/home/abhiroop/archivemind_captures/` (Nov 2-3 JPEG scans + `queue/`)
- `/home/abhiroop/archivemind_client/`, `/home/abhiroop/archivemind_pi/`
- `/home/abhiroop/Documents/` (`DBMS*.pdf`, `u1`, `u2`, `u3`)
- `/etc/systemd/system/archivemind-camera.service` (**disabled**, inactive/dead)
- `/etc/systemd/system/cpu-performance.service` (**enabled**, sets `performance` CPU governor)
- `avahi-daemon` running on `archivemind-pi-2.local` (note: `archivemind-pi.local` did not resolve from Windows)

## 3. Display Stack & Camera Detection

- Display session: LightDM autologin -> `rpd-labwc` (`labwc` Wayland compositor) on `WAYLAND_DISPLAY=wayland-0`. During audit `HDMI-A-1` was disconnected (`NOOP-1` headless `1920x1080` active).
- SDL2 (`2.32.4` via `pygame 2.6.1`): supports `wayland`, `offscreen`, `dummy`, and has DRM/KMS symbols compiled in (`drmModeAddFB2`, `drmModePageFlip`) when no compositor holds DRM master.
- Camera: `0 : ov5647 [2592x1944 10-bit GBRG] (/base/soc/i2c0mux/i2c@1/ov5647@36)` using `/usr/share/libcamera/ipa/rpi/vc4/ov5647.json`.
- Sensor modes:
  - `640x480` [62.50 fps, `(16, 0)/2560x1920` crop]
  - `1296x972` [46.34 fps, `(0, 0)/2592x1944` full-FoV binned] -> **Selected for live view**
  - `1920x1080` [32.81 fps, `(348, 434)/1928x1080` cropped] -> **Excluded**
  - `2592x1944` [15.63 fps, `(0, 0)/2592x1944` full 5MP] -> **Selected for stills**

## 4. Benchmark Spike Results

### Camera Streams (`picamera2` 0.3.37-1, `libcamera` 0.7.2)

| Layout | Measured FPS | Frame Latency (p50 / p95 / max) | CPU % (1-core basis) | RSS MB |
| --- | ---: | --- | ---: | ---: |
| `640x480 BGR888` (`1296x972` sensor, `buf=4`) | 32.39 | 30.6 / 34.7 / 44.0 ms | 24.5% | 54.5 |
| **`640x480 BGR888` (`1296x972` sensor, `buf=3`)** | **33.05** | **30.2 / 33.8 / 40.5 ms** | **25.1%** | **54.5** |
| `640x480 XBGR8888` (`1296x972` sensor, `buf=4`) | 33.04 | 30.1 / 33.2 / 45.3 ms | 24.1% | 55.4 |
| `1296x972` main + `640x480` YUV420 lores | 31.48 | 31.7 / 32.7 / 44.0 ms | 18.2% | 53.2 |
| `1296x972 BGR888` only (`buf=3`) | 33.05 | 30.1 / 30.8 / 41.0 ms | 32.4% | 59.6 |

### Still Capture Mode-Switch Latency (`1296x972` preview -> `2592x1944` still -> preview)

| Mode | Capture Switch | JPEG Encode (q92) | DNG Save | Resume Preview | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| 5MP `BGR888` -> JPEG | 0.499s | 0.327s | — | 0.045s | **0.871s** |
| 5MP `BGR888` + RAW -> JPEG + DNG | 0.596s | 0.207s | 0.621s | 0.046s | **1.469s** |

### UI Toolkit Rendering (`640x480` logical -> `1920x1080` Wayland)

| Toolkit / Mode | FPS | CPU % (1-core basis) | RSS MB | Decision |
| --- | ---: | --- | ---: | --- |
| Pygame SW `scale` + `1920x1080` blit | 14.57 | 112.9% | 155.0 | Rejected (below 24 fps) |
| Pygame SW `scale` subsurface | 19.36 | 125.3% | 155.0 | Rejected (below 24 fps) |
| PyQt5 `QWidget` `QPainter` | 17.09 | 89.0% | 168.3 | Rejected (below 24 fps) |
| **Pygame `FULLSCREEN \| SCALED` (GPU)** | **79.33** (uncapped) / **30.32** (capped) | **33.9%** @ 30fps | **126.1** | **Selected** |

### 5MP Image Processing (`2592x1944`)

| Operation | Time | RSS MB | Notes |
| --- | ---: | ---: | --- |
| Untiled NumPy `33^3` LUT | OOM Killed | >905 MB | Exceeded Pi 3B+ RAM; unusable |
| Tiled NumPy `33^3` LUT (`strip=162`) | 19.370s | 252.3 | Too slow |
| **Pillow `ImageFilter.Color3DLUT` (`33^3`)** | **0.660s** | **150.3** | **Selected (C-level interpolation)** |
| Pillow `Color3DLUT` at `1296x972` | 0.128s | 159.9 | Fast fallback if needed |
| Pillow `UnsharpMask` (5MP) | 1.087s | 233.2 | Use ISP Sharpness + fast mild PIL/strip when enabled |
| Pillow JPEG encode (`q92`, 5MP) | 0.229s | 233.2 | Meets <=2s capture target |
