# RetroCam Engineering Decisions Log

## D01: UI & Display Toolkit — `pygame 2.6.1` (`SDL 2.32.4`) with `FULLSCREEN | SCALED`
- **Choice**: Use `pygame` rendering onto a logical `640x480` 4:3 surface presented via `pygame.FULLSCREEN | pygame.SCALED`.
- **Evidence**: Benchmarks on Pi 3B+ (`wayland-0` @ `1920x1080`) showed software scaling (`14.57-19.36 fps`) and PyQt5 `QWidget` (`17.09 fps`) fail the `>= 24 fps` target, whereas `pygame.FULLSCREEN | pygame.SCALED` uses SDL2's GPU texture scaling to hit `79.33 fps` uncapped and `30.32 fps` at `33.9%` single-core CPU (`126.1 MB` RSS).
- **Portability**: `pygame.Surface` renders identically to `offscreen` PNGs (`640x480` and `320x240`) and converts cleanly via NumPy to `RGB565` bytes for the M7 SPI `/dev/fbN` backend.

## D02: Camera Stream Layout & Pixel Byte Order
- **Choice**: Preview stream `640x480` `BGR888` from full-FoV binned sensor `1296x972`, `buffer_count=3`; still capture switches to `2592x1944` `BGR888` (+ optional RAW DNG).
- **Evidence**: Hardware inspection confirmed `libcamera` `BGR888` yields `[R, G, B]` byte order directly consumable by Pillow and `pygame.image.frombuffer(..., "RGB")` without channel swapping (`RGB888` swapped R and B). `1920x1080` sensor mode is strictly rejected by config validation because it crops `(348, 434)/1928x1080`. Still switch + JPEG save takes `0.871s` (`1.469s` with DNG).

## D03: 5MP LUT Engine — Pillow `ImageFilter.Color3DLUT`
- **Choice**: Convert HaldCLUT / `.cube` tables to `PIL.ImageFilter.Color3DLUT` (33x33x33) instead of NumPy trilinear interpolation.
- **Evidence**: Untiled NumPy trilinear at 5MP triggered the kernel OOM killer; tiled NumPy (`strip=162`) took `19.370s`; Pillow's C `Color3DLUT` completed in `0.660s` at `150.3 MB` RSS. We retain a pure-NumPy reference implementation in unit tests to verify LUT accuracy.

## D04: Camera Orientation Config (`rotation_deg`)
- **Finding**: Visual inspection of `test_default.jpg` showed the OV5647 module is currently inverted 180 degrees.
- **Decision**: Default `camera.rotation_deg: 180` (via `libcamera.Transform(hflip=True, vflip=True)` in ISP hardware, zero CPU cost) and expose a toggle in Settings UI for enclosure remounting.

## D05: Clock Without RTC & Future DS3231 Hook
- **Decision**: Because the Pi 3B+ has no hardware RTC, `retrocam.system.monitor` detects unsynced clocks (e.g. year < 2025 or `systemd-timesyncd` `NTPSynchronized=no`), flags `clock_unsynced: true` in photo JSON sidecars and SQLite, and guarantees collision-free filenames via counter/sequence suffixes. We include a `ClockProvider` / `/dev/rtc0` hook in `system/power.py` so adding an I2C DS3231 (`dtoverlay=i2c-rtc,ds3231`) works automatically later.

## D06: Power-Loss Tolerance & Partitioning Evaluation
- **Constraint**: Powered by a power bank with no graceful power button guarantee.
- **Decision**: All photo/sidecar/thumbnail writes use temp-file + `fsync` + atomic `os.replace` + directory `fsync`; SQLite runs in `WAL` mode with `synchronous=NORMAL` (or `FULL` on critical transitions). Rootfs overlay/separate partition evaluation is documented in M6 and NOT forced destructively on the single-partition SD card without explicit partitioning approval.

## D07: Boot-to-Camera Display Strategy
- **Finding**: LightDM currently autologins `abhiroop` into `labwc` (`rpd-labwc`), occupying `/dev/dri/card0`.
- **Decision**: Evaluate and benchmark `cage` minimal Wayland kiosk vs console `kmsdrm` in M6, keeping `/boot/firmware/nocam` as the instant escape hatch to normal desktop/console.

## D08: 36-Preset Library Licensing & G'MIC `13^3` `.cube` Format
- **Finding**: Upstream verification of `gmic.eu/color_presets/` confirmed that Pat David's `Films: Instant [Consumer]`, `Instant [Pro]`, `Black and White`, `Negative`, and `Slide [Color]` LUTs carry explicit **CC BY-SA 4.0** licensing (`RawTherapee Film Simulation Collection`). In contrast, G'MIC's `Others` pack has anonymous/unlicensed community origins (`author=0`), Stuart Sowerby's `Fuji XTrans III` lists only `©` copyright, and Juan Melara's `Print Films` lacks an explicit permissive license.
- **Decision**: Bundle only cleared `13x13x13` `.cube` LUTs (`29` CC BY-SA 4.0 files in `assets/luts/`), exclude uncleared third-party LUT binaries, and implement Group C (`Expired / Faded`) and Group E (`Digicam 2003`, `Disposable Flash`, `Y2K Compact`) cleanly via Pat David CC BY-SA 4.0 base LUTs + original seeded RetroCam DSP (`artifacts.py`). Pre-blending identity + LUT inside `apply_lut_pillow` removes a full-res `Image.blend` pass (`6.3 ms` live preview on `214x160` + smoothscale).

## D09: Strict Monochrome Modern UI with Dark/Light Modes & 3x Supersampled Icons
- **Choice**: Replace 90s wireframe rectangles and basic line icons with frosted translucent panels (`draw_alpha_rect`), rounded pills, iOS/Leica-style monochrome switches & strength sliders, corner reticle ticks, and `3x` LANCZOS supersampled vector icons (`theme.py`), supporting live **Dark Mode** (`#000` / `#F8F8FA`) and **Light Mode** (`#F2F2F5` / `#0E0E12`) switching while keeping live video the sole color element.

## D10: Deterministic Per-Photo Seed Persistence
- **Decision**: Every still capture receives a random `render_seed` recorded in JSON sidecars (`settings.preset_seed`) and SQLite (`photos.render_seed`) so grain, chemistry streaks/blotches, light leaks, dust/scratches, and cardstock paper tooth are reproducible pixel-for-pixel.
