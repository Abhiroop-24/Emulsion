# RetroCam Architecture

## 1. Process & Threading Model

RetroCam runs as a single supervised Python process (`python3 -m retrocam.main`) to share frame memory cleanly inside the `<= 300 MB` RSS budget on the 905 MB Pi 3B+, with strict non-blocking separation:

1. **UI / Render Loop (Main Thread)**: Owns `DisplayBackend` (`640x480` logical canvas), `InputSource`, UI `StateMachine`, and `30 fps` cadence. Never waits on disk I/O, still processing, or network.
2. **Camera Service Thread**: Owns `Picamera2` lifecycle, applies live AE/AWB/Manual/Scene/Zoom controls, publishes latest preview frame + metadata into a 1-slot lock-free/latest-wins buffer, and executes still mode switches on capture requests.
3. **Processing Worker Thread (`queue.Queue`)**: Receives raw/5MP captured frames, runs calibration flat-field + sharpen + LUT/look + frame + date stamp + EXIF JPEG + thumbnail, writes atomically to `~/DCIM/YYYY-MM-DD/`, writes JSON sidecar, inserts into SQLite WAL index + `upload_queue`.
4. **Sync Worker Thread**: Polls SQLite `upload_queue`, checks Wi-Fi/route health, runs `rclone copyto` with `--bwlimit`, verifies remote size/hash, retries with exponential backoff (`5s -> 15s -> 60s -> 300s`). Never blocks UI or capture.
5. **System Monitor Thread (every 2s)**: Samples CPU temp (`vcgencmd measure_temp`), throttle flags (`vcgencmd get_throttled`), free disk space, Wi-Fi RSSI/link, and `timedatectl` NTP sync state.

## 2. Module Layout & Typed Interfaces

- `retrocam.config`: Typed dataclasses (`RetroCamConfig`) + strict YAML startup validator.
- `retrocam.camera`: `CameraBackend` `Protocol` (`Picamera2Backend`, `FakeCameraBackend`), `controls.py` (hardware-clamped ranges), `scenes.py`.
- `retrocam.calibration`: OV5647 clone flat-field correction, hot-pixel repair, diagnostic tool.
- `retrocam.pipeline`: Fast preview histogram, `ScalerCrop` zoom math, background still processor.
- `retrocam.looks`: HaldCLUT / `.cube` loader, Pillow `Color3DLUT` runner, Polaroid & Digicam-2000s procedural effects, frames, date stamps.
- `retrocam.display`: `DisplayBackend` `Protocol` (`SdlDisplayBackend`, `HeadlessDisplayBackend`, `SpiFbDisplayStub`).
- `retrocam.input`: `InputSource` `Protocol` (`SdlInputSource`, abstract `InputEvent` mapping for mouse/wheel/keyboard and future M7 GPIO/touch).
- `retrocam.ui`: Design system (`theme.py`), state machine (`state.py`), large-target widgets legible at `320x240`, screens 1-7.
- `retrocam.storage`: Atomic file writer, SQLite WAL repository, JSON sidecars, storage quota manager.
- `retrocam.sync`: `rclone` queue worker & status reporter.
- `retrocam.system`: Hardware health monitor, safe shutdown, RTC hook, `nocam` flag check.

## 3. UI State Machine

States: `LIVE` <-> `QUICK_MENU` <-> `FULL_MENU` <-> `MANUAL` <-> `GALLERY` <-> `SETTINGS`, plus transient `CAPTURING` (countdown/shutter flash) and non-fatal `ERROR` banner/toast recovery.

## 4. Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| 905 MB RAM OOM during 5MP processing | C `Color3DLUT`, strip-based flat-field (`162` rows), burst cap (`<=5`), explicit array release |
| Power cut mid-write corrupting photo or DB | Temp file + `fsync` + `os.replace` + dir `fsync`; SQLite WAL mode |
| Camera missing/busy at boot | Catch open failure, show friendly retry screen + background reconnect loop; never stack-trace |
| No RTC after offline cold boot | Detect `NTPSynchronized=no` / stale date, mark sidecar `clock_unsynced: true`, suffix unique filenames |
| HDMI vs 320x240 SPI TFT legibility | Logical `640x480` grid with >=14px body / >=18px headers and >=44px hit targets (still >=22px at 320x240) |
