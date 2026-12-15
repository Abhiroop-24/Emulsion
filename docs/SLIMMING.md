# OS Slimming, Boot Kiosk, and Restore Steps

## 1. Boot-to-Camera Architecture (`cage` vs `kmsdrm` vs `lightdm`)

- **Chosen method**: `systemd` (`retrocam.service`) launching `cage` (minimal single-app Wayland kiosk compositor, `0.3.1`) on `tty1`, with `lightdm.service` gated by `ConditionPathExists=/boot/firmware/nocam`.
- **Why**:
  - Skips LightDM greeter, `labwc`, `lxpanel`, `pcmanfm`, `pipewire`, and `gvfs` desktop overhead (~150 MB RAM saved).
  - Provides hardware VC4 V3D OpenGL ES 2.0 `pygame.SCALED` rendering + USB mouse input out of the box on HDMI, AND automatically falls back to `WLR_BACKENDS=headless` if no HDMI display is attached at boot (verified in M6).
  - Ready for M7 SPI TFT: `launch_retrocam.sh` detects `display_backend: spi_fb` and launches `retrocam.main` directly without `cage`.
  - **Dev escape hatch**: `sudo touch /boot/firmware/nocam && sudo reboot` (or creating empty `nocam` file on the FAT32 `bootfs` partition from a PC) skips `retrocam.service` and boots the stock desktop.

## 2. Services Disabled (Non-Destructive, Reversible)

Kept untouched: `ssh.service`, `NetworkManager.service`, `wpa_supplicant.service`, `avahi-daemon.service`, `bluetooth.service`, `systemd-timesyncd.service`, `cpu-performance.service`, `rclone`, `libcamera`/`picamera2`.

Disabled via `deploy/slimming_apply.sh` (saved in `deploy/disabled_units.txt`):
- `glamor-test.service` (589ms; Xorg desktop glamor test)
- `rp1-test.service` (582ms; Pi 5 RP1 probe on Pi 3B+)
- `accounts-daemon.service` (1.851s; desktop greeter user accounts daemon)
- `wayvnc-control.service` (desktop VNC session helper)
- `e2scrub_all.timer` (background LVM/ext4 scrub timer)

## 3. Optional Heavy Package Purge List (Not Executed Automatically)

22 GB of SD space is free; therefore no packages were purged automatically. If future SD space slimming is desired, the largest non-essential desktop packages observed were:
`chromium` (297 MB), `firefox` (293 MB), `chromium-l10n` (117 MB), `chromium-common` (85 MB), `rpi-userguide` (59 MB), `realvnc-vnc-server` (40 MB), `pocketsphinx-en-us` (37 MB), `rpi-imager` (33 MB).

## 4. ZRAM Evaluation

Debian Trixie (`rpi-swap` + `systemd-zram-generator`) already runs `/dev/zram0` (`926,716 KB` = ~905 MB compressed zram at priority `100`, `147 MB` actively paged cleanly without SD swap wear). Keeping stock `rpi-swap` zram active provides safe headroom for 5MP image buffers alongside the 905 MB physical RAM.

## 5. Restore Procedure

Run `/home/abhiroop/retrocam/deploy/slimming_restore.sh` and reboot to restore stock LightDM desktop boot and Plymouth theme.
