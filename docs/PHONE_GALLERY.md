# Phone gallery

Browse, save and shoot from your phone's browser. No app, no internet needed.

## Open it

1. On the camera: **Gallery → phone button** (top bar), or **Settings → Phone gallery**.
2. Point the phone's camera at the QR code and tap the link.

The phone and the camera must be on the same network: home Wi-Fi, or the camera joined to
the phone's hotspot (`Hotspot S25` profile). The page stays signed in for 30 days.

## What it does

| Tab | Features |
|---|---|
| **Photos** | Grid grouped by day, filters (All, Favourites, each look used), "developing" shimmer while a look renders, new shots fade in like a print developing, upload badge on photos not yet on Drive |
| Viewer | Swipe between photos, double-tap to zoom, swipe down to close, **Compare** slider (original vs look), **Save** (with the look / without the look / straight from the sensor), favourite, delete (warns if not on Drive yet), details (shutter, ISO, EV, white balance in K, light in lux, flash, save time) |
| Select | Long-press or the tick button: download several as one ZIP, favourite or delete in one go |
| **Remote** | Live view from the camera (~3 fps), shutter with a 3 s or 10 s self-timer, last shot appears with a pop |
| **Camera** | Drive upload progress with **Retry now**, photo count and free space, current look, temperature, Wi-Fi, phones connected |

The page follows the phone's light or dark setting and uses the camera's fonts.

## Privacy

- The QR link carries a random 12-character key (`~/.local/share/retrocam/phone_gallery_token`,
  readable only by the camera user). Without it every page and photo returns *403*.
- The key is swapped for a cookie on first open, so it doesn't stay in the address bar.
- **New link** on the camera's Phone gallery screen issues a new key and signs every phone out.
- Plain HTTP on the local network: anyone on the same Wi-Fi who has the link can open it.
  Because of HTTP, Android's share sheet isn't offered; Save puts photos in Downloads.

## Settings (`config/app.yaml`)

```yaml
phone:
  enabled: true
  port: 8080
  allow_delete: true     # phones may delete photos (always asks first)
  remote_shutter: true   # phones may take photos
```

## Measured on the Pi 3B+ (16 Dec 2026)

- Page load 0.14 s, photo list 0.12 s, a full photo 0.09 s, a 3-photo ZIP 0.37 s (over Wi-Fi).
- Remote live view: ~3 fps to the phone; the camera's own screen stays at 30 fps, Python CPU 74 % → 79 %.
- Remote shutter → photo saved: 3.4 s, same as the camera's own button.

## Developing the page on a laptop

`python tools/phone_gallery_dev.py --data <copy of the camera's DB, DCIM and thumbs>` serves it on
`http://127.0.0.1:8090` with a fake shutter and preview.
