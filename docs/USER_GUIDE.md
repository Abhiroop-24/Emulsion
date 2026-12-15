# RetroCam User Guide

---

## Guide 1 — Using Your RetroCam (Quick Start)

RetroCam is built to work like a dedicated pocket digital camera. Just turn it on, point, shoot, and turn it off safely when done.

### 1. Turning On
1. Plug in your power bank.
2. You will see a black screen with a subtle **RetroCam** camera emblem for ~30 seconds while it starts up.
3. Wait until the live camera view appears — no login or desktop needed!

### 2. Taking a Photo
- Click the big **`SHOT`** button at the bottom-right (or press the **`Space`** key).
- The screen flashes black once like a camera shutter, and your photo saves in the background.
- If a **Look** (like **Polaroid 600** or **Digicam-2000s**) is selected, **`PROC 1`** appears briefly at the top while it finishes developing (~2–3 seconds) — you don't have to wait before lining up your next shot!
- Using the **Timer** (`2s` or `10s`): pressing **`SHOT`** shows a large countdown on screen. Click **`CANCEL`** (or press `Esc`) to stop a countdown.

### 3. What Every Icon & Button on Screen Means

**Top Bar (left to right):**
- **`AUTO` / `MANUAL` / Scene (`PORTRAIT`, `LANDSCAPE`, `NIGHT`, `SPORTS`, `BACKLIGHT`, `INDOOR`)**: Click to open Scene & Shooting Mode selection. **`AUTO`** works great everywhere; pick **`NIGHT`** after dark or **`PORTRAIT`** for people.
- **Look Pill (`NONE`, `TRI-X`, `B&W HC`, `POLA 600`, `POLA EXP`, `FADED`, `DIGI 2K`)**: Click to cycle through film looks, including:
  - **Polaroid 600 Warm (`POLA 600`)** & **Polaroid Expired (`POLA EXP`)**: Warm/vintage instant tones with soft glow, vignette, and a classic 1:1 white Polaroid border with handwritten date caption (when Date Stamp is ON).
  - **Digicam-2000s (`DIGI 2K`)**: Punchy early-2000s compact digicam contrast/color with an orange retro LED date stamp (when Date Stamp is ON).
  - **Tri-X (`TRI-X`) & B&W High-Contrast (`B&W HC`)**: Classic monochrome film grain.
  - **Faded Film (`FADED`)**: Soft lifted-black analog pastel film look.
- **`1x` / `2x` / `4x`**: Click (or scroll the mouse wheel on live view) to zoom in digitally.
- **Clock / Timer (`OFF` / `2s` / `10s`)**: Self-timer delay before taking the shot.
- **Storage / Sync / Temp (`22.1G LOC 41C`)**:
  - `22.1G`: Free storage left (`LOW!` means card is getting full).
  - `LOC`: Photos are saved locally only. **`SYNC`**: Google Drive auto-backup is active. **`Q:3`**: 3 photos waiting in queue to upload when Wi-Fi is available.
  - `41C`: Camera CPU temperature.
  - **Triangle `!` icon**: Appears if power cable/battery voltage is low, disk is nearly full, temperature is high, or clock hasn't synced with Wi-Fi yet.
- **Gear Icon (top-right)**: Opens **Settings**.

**Bottom Bar (left to right):**
- **`ISO` / `SHUT` / `EV` / `WB`**: Live exposure values (clicking any opens the Manual dials screen, where scrolling the mouse wheel adjusts brightness/shutter/ISO/white balance).
- **Histogram Box**: Shows live brightness balance (left = shadows, right = bright highlights).
- **`Fn`**: Opens the **Quick Menu** grid for fast changes to Mode, Look, Look Strength, Timer, Burst (`x1` / `x3` / `x5`), Zoom, and White Balance.
- **Small Photo Thumbnail**: Shows your last captured photo — click to open the **Gallery**.
- **`SHOT` (or `SHOT x3`)**: Shutter button.

### 4. Viewing & Deleting Photos (Gallery)
- Open the Gallery by clicking the small thumbnail box (or pressing **`G`**).
- Click any photo to view it fullscreen:
  - **`<`** and **`>`** arrows (or arrow keys / scroll wheel) browse photos.
  - **`INFO`** toggles capture details (date, ISO, shutter, look, cloud sync state).
  - **`DELETE`** asks **`DELETE THIS PHOTO?`** before removing it.
  - **`GRID`** returns to thumbnails; **`BACK`** (or **`Esc`**) returns to shooting.

### 5. How to Power Off Safely
Please don't just yank the power cable if possible:
1. Click the **Gear Icon** (top-right) to open **Settings**.
2. Click **`DOWN`** (or scroll down) and click **`Safe Power Off`**.
3. Click **`POWER OFF`** to confirm.
4. Wait ~5–10 seconds until the screen stays off / the green activity light stops blinking, then unplug the power bank.

*(If power ever cuts out accidentally, don't worry — saved photos and your upload queue are protected and will recover automatically next time you switch it on!)*

---

## Guide 2 — Owner / Technical Guide (Abhiroop)

### 1. SSH Access, Logs & Service Control
- Connect (note `archivemind-pi-2.local` is the active mDNS hostname; `192.168.1.12` is static/current LAN IP):
  ```bash
  ssh abhiroop@192.168.1.12
  ```
- Service management:
  ```bash
  sudo systemctl status retrocam.service
  sudo systemctl restart retrocam.service
  journalctl -u retrocam.service -n 100 -f
  ```
- App logs & DB: `~/.local/share/retrocam/logs/retrocam.log` and `~/.local/share/retrocam/retrocam.db` (`WAL` mode).
- Photos on disk: `~/DCIM/YYYY-MM-DD/IMG_YYYYMMDD_HHMMSS.jpg` (+ JSON sidecars, optional `.dng` / `_orig.jpg`, and `.thumbs/`).

### 2. Dev Escape Hatch (Get Stock Desktop Back Anytime)
- Over SSH:
  ```bash
  sudo touch /boot/firmware/nocam && sudo reboot
  ```
- Physically from Windows/PC: insert SD card, create an empty file named `nocam` in the FAT32 `bootfs` partition. Removing `/boot/firmware/nocam` (`sudo rm /boot/firmware/nocam && sudo reboot`) restores kiosk boot.
- To undo all OS service slimming & Plymouth theme changes permanently: `/home/abhiroop/retrocam/deploy/slimming_restore.sh`.

### 3. Complete Interactive Google Drive Setup (`rclone config`)
OAuth credentials are intentionally left unconfigured so tokens stay exclusively on your Pi:
1. SSH in and run:
   ```bash
   rclone config
   ```
   - `n` -> Name: **`gdrive`**
   - Storage type: **`drive`** (Google Drive)
   - Leave `client_id` / `client_secret` blank -> Scope: **`1`** (or `2` `drive.file`) -> leave `root_folder_id` blank -> `Use auto config?`: **`n`** -> run `rclone authorize "drive"` on your Windows PC and paste the token back -> Shared Drive: **`n`** -> Confirm `y`, quit `q`.
2. Tighten config file permissions & verify remote:
   ```bash
   chmod 700 ~/.config/rclone && chmod 600 ~/.config/rclone/rclone.conf
   rclone lsd gdrive:
   ```
3. Turn **`Google Drive Sync`** **ON** in RetroCam **Settings** (or set `sync.enabled: true` in `~/retrocam/config/app.yaml` and restart `retrocam.service`). Photos sync automatically into `gdrive:RetroCam/YYYY-MM-DD/` at `--bwlimit 512k` with size/MD5 checks.

### 4. Keyboard Shortcuts Reference
- `Space`: Shutter (takes photo / cancels menu back to live)
- `F`: Toggle Quick Menu (`Fn`) | `M`: Toggle Manual Dials | `G`: Gallery | `S`: Settings
- `L`: Cycle Looks | `Z`: Cycle Digital Zoom (`1x/2x/4x`)
- `Arrow keys` + `Enter`: Navigate dials/menus/gallery | `Esc`: Back / Cancel countdown | `Q`: Quit app process (note systemd `Watchdog` / `Restart=always` restarts it unless stopped via `systemctl stop`).

### 5. Real Power-Loss Test Checklist (Perform Physically Before Gifting)
Because yanking power over SSH cuts your terminal, run these two quick physical tests once Drive sync is enabled:
1. **Mid-Capture Power Pull**:
   - Select **`POLA 600`** look and press **`SHOT`** (`Space`).
   - Immediately (within ~0.5–1.5s while the black flash / `PROC 1` badge is active) **unplug the USB power bank cable from the Pi**.
   - Wait 5 seconds, plug power back in, let RetroCam cold-boot (~30s), then SSH in and verify:
     ```bash
     sqlite3 ~/.local/share/retrocam/retrocam.db "PRAGMA integrity_check;"
     ls -la ~/DCIM/$(date +%Y-%m-%d)/
     find ~/DCIM -name ".*.tmp"
     ```
   - **Expected**: `PRAGMA integrity_check` returns `ok`; zero orphaned half-written `.jpg` files in final `IMG_*.jpg` paths (either clean pre-rename absence or complete valid JPEG); RetroCam boots cleanly back into Live View with no stack trace.
2. **Mid-Upload Power Pull**:
   - Shoot 3–4 quick photos with Wi-Fi + `Google Drive Sync` enabled so `Q:n` shows pending uploads.
   - Wait ~3s into active uploading (`journalctl -u retrocam.service -f` or `Q:` counting down) and **pull USB power** again.
   - Plug power back in and let it boot; RetroCam's startup DB reset moves any `in_progress` row back to `pending`, resumes uploading remaining items, verifies size/MD5 on Drive (`rclone ls gdrive:RetroCam/$(date +%Y-%m-%d)/`), and drains `Q:` to `0`.

### 6. Future Hardware Changes
- **Flipping Camera Upright When Cased**: Set **Settings -> Sensor Orientation** to `0 DEG` (or `rotation_deg: 0` in `~/retrocam/config/camera.yaml`).
- **Custom White-Card Flat-Field Calibration**: Point at an evenly lit matte white surface and run:
  ```bash
  sudo systemctl stop retrocam.service
  PYTHONPATH=~/retrocam/src python3 -m retrocam.calibration.tools --capture-flatfield
  sudo systemctl start retrocam.service
  ```
- **Adding the 3.2" SPI TFT (`SKU TIFDP0056`) + Physical Buttons (M7)**: Set `display.backend: spi_fb` and configure framebuffer/GPIO mappings once wired; `launch_retrocam.sh` skips `cage` automatically for direct RGB565 rendering.
