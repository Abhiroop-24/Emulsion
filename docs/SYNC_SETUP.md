# Storage and Google Drive sync

## On the card

```
~/DCIM/20261216/IMG_0042.jpg              final photo (with the Look)
~/DCIM/20261216/IMG_0042.json             sidecar: camera, flash, settings, seed, files, sync
~/DCIM/20261216/IMG_0042_orig.jpg         cleaned original, no Look ("Save original" on)
~/DCIM/20261216/IMG_0042_unfiltered.jpg   exactly what the camera produced ("Save original" on)
~/DCIM/20261216/IMG_0042.dng              raw ("Save RAW" on)
~/DCIM/.img_counter                       last number used (continues across days, wraps 9999 -> 0001)
~/.local/share/retrocam/retrocam.db       photo index and upload queue (SQLite, WAL)
```

Photos taken before this layout keep their old names (`2026-12-15/IMG_20261215_193600.jpg`).

- Every file is written to a temporary name, flushed to disk and renamed, so a power cut
  leaves either the old file or the new one, never half a file.
- Saving is in two steps. The cleaned photo is saved about 2.6 s after the shutter (Pi 3B+, 2 MP),
  together with its sidecar and gallery entry. The Look then renders in the background, 1.3–2.8 s
  more, and replaces the JPEG in one atomic rename. A render cut off by a crash or power loss is
  redone at the next start. If a render fails, the cleaned photo is kept and uploaded.
- The camera refuses to shoot below 80 MB free and warns below 500 MB.

## Upload queue

Only the final JPEG is uploaded, to `gdrive:RetroCam/YYYYMMDD/IMG_NNNN.jpg`. The queue is
in SQLite, so it survives restarts and power cuts.

- Retries: 5 s, 15 s, 45 s, 2 min, 5 min, 10 min, then every 15 min (±20 %).
- Offline: before each upload the camera checks that Google is reachable (about 0.2 s).
  While it isn't, nothing is attempted and no retries are used up; the live view shows
  "Offline ↑N". When the network returns, uploads resume within 30 s.
- Each upload is verified: the remote size must match, and the MD5 when Drive reports one.
- Local photos are never deleted after upload (`delete_after_upload: false` in `config/app.yaml`).

## Connecting Google Drive (`rclone config`)

Run this on the Pi over SSH. Its browser step happens on your computer.

1. On the Pi: `rclone config`
2. `n` (new remote), name: `gdrive`
3. Storage: type `drive` (Google Drive)
4. `client_id` and `client_secret`: press Enter to leave blank. (Your own client ID from
   Google Cloud Console avoids rclone's shared rate limit, but isn't needed for one camera.)
5. `scope`: choose **`drive.file`** (rclone can only see files it created). This is the safest
   choice for a camera. `drive` (full access to your whole Drive) also works.
6. `service_account_file`: Enter (blank).
7. "Edit advanced config?" `n`
8. "Use auto config?" / "Use web browser to automatically authenticate?" **`n`** (the Pi has no browser).
9. rclone prints a command like `rclone authorize "drive" "eyJzY29wZSI6..."`. On a computer
   with a browser and rclone installed (any version ≥ 1.60), run exactly that command, sign
   in to Google, allow access, and copy the token block it prints.
10. Back on the Pi, paste it at `config_token>`.
11. "Configure this as a Shared Drive?" `n`, then `y` to keep the remote, then `q`.
12. Check: `rclone lsd gdrive:` lists your Drive folders, and
    `rclone mkdir gdrive:RetroCam` creates the camera's folder.

The token is stored in `~/.config/rclone/rclone.conf` on the Pi only. It is never
in the repo. To revoke access, remove "rclone" at https://myaccount.google.com/permissions.

**Current Pi:** `gdrive` is already configured with `scope = drive` (full Drive access).
To narrow it to `drive.file`, run `rclone config update gdrive scope drive.file` and then
`rclone config reconnect gdrive:` (steps 8–10 above). Then check that `rclone lsd gdrive:RetroCam`
still lists the day folders. If it doesn't, rclone will start a new `RetroCam` folder beside the old one.

## Wi-Fi networks

The camera joins whichever saved network is in range; home is preferred when both are.

| Profile | SSID | Priority |
|---|---|---|
| `Airtel_Kotian` | home Wi-Fi | 10 |
| `Hotspot S25` | `Abhiroop's S25` (phone hotspot, WPA2, 2.4 GHz) | 5 |

Tested on 16 Dec 2026: joined the hotspot in 6.8 s, Google reachable 0.8 s later, ping 54 ms,
a 300 KB upload to Drive took 8.7 s.

Both profiles autoconnect with unlimited retries (`connection.autoconnect-retries 0`) and Wi-Fi
power saving off. NetworkManager never leaves a working network by itself, so
`wifi-prefer-home.timer` (every 20 s, `deploy/wifi-prefer-home.sh`) switches from the hotspot back
to home Wi-Fi whenever home is in range with signal 30 % or more; if that fails it waits 5 minutes
and NetworkManager stays on (or returns to) the hotspot. Its log: `journalctl -t wifi-prefer-home`.

Passwords live only in `/etc/NetworkManager/system-connections/` on the Pi (root-only), never in git.
Add another network with:

```bash
sudo nmcli con add type wifi ifname wlan0 con-name "Name" ssid "SSID" \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "PASSWORD" connection.autoconnect-priority 5
```

The Pi 3B+ can't join a WPA3-only hotspot: set the phone's hotspot security to WPA2 or WPA2/WPA3.
When there is no internet, uploads pause ("Offline ↑N" on the live view) without using up retries,
and the camera checks again every 10 s; the log says whether it had no Wi-Fi or Wi-Fi without internet.
