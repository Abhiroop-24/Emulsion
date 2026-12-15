# Power-Loss Robustness, Watchdog & RootFS Evaluation

## 1. Atomic Write & Database Protections Implemented

1. **DCIM & Sidecar Writes**: Every JPEG, optional DNG, thumbnail, and JSON sidecar is written to a hidden `.tmp` file in the destination directory, `flush()` + `os.fsync()`'d, atomically renamed via `os.replace()`, and parent-directory `fsync()`'d.
2. **SQLite WAL Persistence**: `retrocam.db` uses `journal_mode=WAL`, `synchronous=NORMAL`, and resets any `in_progress` upload rows back to `pending` on startup. Verified with a real `SIGKILL` (`kill -9`) mid-write test (`PRAGMA integrity_check == 'ok'`).
3. **Bounded SD Log Writes**: `/etc/systemd/journald.conf.d/retrocam.conf` caps persistent journal logs to `32M` with `SyncIntervalSec=30s`.
4. **Systemd Hardware/Process Watchdog**: `retrocam.service` uses `Type=notify`, `NotifyAccess=all`, `WatchdogSec=25s`, and `Restart=always`. RetroCam's UI loop sends `WATCHDOG=1` every 5s via `$NOTIFY_SOCKET`.
5. **Safe Shutdown**: Settings -> `Safe Power Off` waits for the background processing worker to drain, calls `os.sync()`, and executes `sudo -n systemctl poweroff`.

## 2. Read-Only RootFS + Separate Writable Photos Partition Evaluation

- **Current SD layout**: `/dev/mmcblk0p1` (`vfat`, `/boot/firmware`, 505 MB) and `/dev/mmcblk0p2` (`ext4`, `/`, 29 GB, `fsck.repair=yes` in `cmdline.txt`).
- **Evaluation**: Moving to `overlayroot` (read-only rootfs) with a third `ext4` or `f2fs` partition mounted at `/home/abhiroop/DCIM` + `/home/abhiroop/.local/share/retrocam` eliminates nearly all risk of rootfs OS corruption when the power bank is pulled without warning.
- **Why not applied live over SSH**: Shrinking and repartitioning the mounted live root filesystem `/dev/mmcblk0p2` cannot be done safely online without risking unbootable rootfs. Recommended offline procedure if converting to a sealed appliance SD card: shrink `mmcblk0p2` offline (to ~8 GB), create `mmcblk0p3` (`ext4` labeled `retrocam-data`) mounted at `/var/lib/retrocam`, point `dcim_dir`/`data_dir` there, and enable `raspi-config` overlayfs (`overlayroot`) on `/` with `nocam` still accessible on `bootfs`.
