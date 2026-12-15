# RetroCam User Guide

---

## Guide 1 — Using Your RetroCam (Quick Start)

RetroCam is designed like a sleek modern pocket camera in pure black and white — your photo preview is the only color on screen.

### 1. Turning On
1. Plug in your power bank.
2. You will see a clean black boot emblem (~30 seconds), then the live camera opens automatically.

### 2. Taking a Photo
- Click the round **`SHOT`** button at the bottom-right (or press **`Space`**).
- The screen flashes like a shutter and saves in the background. When using a film preset (like **Instant 600 Warm**), **`DEV 1`** appears briefly at the top while it finishes developing — you can keep framing your next shot right away!
- **Timer (`2s` / `10s`)**: Shows a large countdown on screen; click **`CANCEL`** (or `Esc`) to stop.

### 3. Dark Mode, Light Mode & Icons Explained

**Top Bar:**
- **`AUTO` / Scene (`PORTRAIT`, `NIGHT`, etc.) / `MANUAL`**: Shooting mode (`AUTO` works great everywhere; pick `NIGHT` after dark).
- **Preset Pill (`NATURAL`, `600 WARM`, `CLSC 400`, etc.)**: Opens the **Presets** carousel (`36` presets across **A. Instant Colour**, **B. Instant B&W**, **C. Expired / Faded**, **D. 35mm / Film**, and **E. Digicam & Flash**).
- **`1x` / `2x` / `4x`**: Digital zoom (click or scroll wheel on live view).
- **Stopwatch + `OFF`/`2s`/`10s`**: Self-timer.
- **`PK 8/8` (when using instant presets)**: Cosmetic 8-shot film-pack counter (resets automatically at 0, tap to reload a fresh pack; never blocks shooting).
- **`22G LOC` / `SYNC` / `Q:n`**: Free storage and Google Drive backup status (`Q:3` means 3 photos waiting for Wi-Fi).
- **Moon / Sun Icon**: One-tap toggle between **Dark Mode** and **Light Mode** monochrome themes!
- **Gear Icon (top-right)**: Opens **Settings**.

**Bottom Control Deck:**
- **`ISO` / `SHUT` / `EV` / `WB`**: Live exposure telemetry (tap any value to adjust manual dials with mouse wheel or `+/-`).
- **Histogram Graph**: Smooth brightness curve (left = shadows, right = highlights).
- **`Fn`**: Opens Quick Menu tiles.
- **`LUT` (Overlapping Frames Icon)**: Opens the **Presets Carousel**:
  - Filter by **`★ 6` (Favorites)**, **`ALL`**, **`A·INST`**, **`B·B&W`**, **`C·FADE`**, **`D·FILM`**, **`E·DIGI`**.
  - Star up to `6` favorites for instant switching with **`L`**.
  - Drag/click the **Strength (`0–100%`)** slider, and toggle **Film Frame** (square instant, mini portrait, wide card, or 35mm sprocket holes) or **Grain / Leaks / Chem** independently.
- **Thumbnail Preview**: Opens the **Gallery**. Newly snapped instant-film photos fade smoothly from milky developer white to full print over **~6.5 seconds** in Gallery view (tap **`DEVELOP`** anytime to replay!).
- **Round **`SHOT`** Ring**: Captures photo.

### 4. How to Power Off Safely
1. Tap the top-right **Gear Icon** -> scroll **`DOWN`** -> **`Safe Power Off`** -> **`POWER OFF`**.
2. Wait ~5–10 seconds for the screen & green LED activity to stop before unplugging.

---

## Guide 2 — Owner / Technical Guide (Abhiroop)

### 1. SSH, Service, HDMI & Dev Escape Hatch
- SSH: `ssh abhiroop@192.168.1.12` (or `archivemind-pi-2.local`).
- HDMI monitor: Connect HDMI + mouse **before** booting, or restart the service after plugging in:
  ```bash
  sudo systemctl restart retrocam.service
  ```
- Logs: `journalctl -u retrocam.service -n 100 -f` and `~/.local/share/retrocam/logs/retrocam.log`.
- Dev desktop escape hatch: `sudo touch /boot/firmware/nocam && sudo reboot` (remove `/boot/firmware/nocam` to re-enable kiosk boot). Undo slimming: `~/retrocam/deploy/slimming_restore.sh`.

### 2. Google Drive Setup (`rclone config`)
```bash
ssh abhiroop@192.168.1.12
rclone config
# n -> name: gdrive -> storage: drive -> blank client_id/secret -> scope 1 -> auto config n -> authorize on PC -> shared drive n -> y -> q
chmod 700 ~/.config/rclone && chmod 600 ~/.config/rclone/rclone.conf
rclone lsd gdrive:
```
Then toggle **`Google Drive Sync`** **ON** in **Settings** (`sync.enabled: true` in `~/retrocam/config/app.yaml`).

### 3. Real Power-Loss Test Checklist (Before Gifting)
1. **Mid-Capture pull**: Select **`Instant 600 Warm`**, press **`Space`**, unplug USB power `~0.5–1.5s` later during shutter flash / `DEV 1`. Reconnect, verify clean boot, and run:
   ```bash
   sqlite3 ~/.local/share/retrocam/retrocam.db "PRAGMA integrity_check;"
   ls -la ~/DCIM/$(date +%Y-%m-%d)/
   find ~/DCIM -name ".*.tmp"
   ```
   Expected: `ok`, zero orphaned half-written `IMG_*.jpg` files.
2. **Mid-Upload pull**: Enable Wi-Fi + Google Drive sync, shoot 3–4 shots so `Q:n` is non-zero, pull USB power mid-upload, plug back in, and verify `Q:` drains to `0` with complete files in `rclone ls gdrive:RetroCam/$(date +%Y-%m-%d)/`.

### 4. Keyboard Shortcuts & Hardware Notes
- `Space`: Shutter | `P`: Presets Carousel | `T`: Toggle Dark/Light Theme | `L`: Cycle Favorites | `F`: Quick Menu | `M`: Manual Dials | `G`: Gallery | `S`: Settings | `Z`: Zoom | Arrows/`Enter`: Navigate | `Esc`: Back.
- Flipping sensor upright in enclosure: Settings -> **`Sensor Orientation`** -> `0 DEG`.
- Re-calibrating flat-field: `sudo systemctl stop retrocam.service && PYTHONPATH=~/retrocam/src python3 -m retrocam.calibration.tools --capture-flatfield && sudo systemctl start retrocam.service`.
