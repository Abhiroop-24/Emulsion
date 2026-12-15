# RetroCam Third-Party Credits & Licenses

## 1. Film Simulation LUT Presets (`assets/luts/*.cube`)

Converted to 33x33x33 `.cube` tables from community HaldCLUT images mirrored in [cedeber/hald-clut](https://github.com/cedeber/hald-clut):

| RetroCam Look | Upstream Preset | Collection & Authors | License |
| --- | --- | --- | --- |
| `tri_x.cube` (`tri_x`) | `Kodak TRI-X 400 2.png` | RawTherapee Film Simulation Collection (v2015-09-20) — Pat David, Pavlov Dmitry, Michael Ezra | **CC BY-SA 4.0** |
| `bw_high.cube` (`bw_high`) | `Polaroid 665 Negative HC.png` | RawTherapee Film Simulation Collection (v2015-09-20) — Pat David, Pavlov Dmitry, Michael Ezra | **CC BY-SA 4.0** |
| `polaroid_600.cube` (`polaroid_600`) | `Polaroid 690 Warm 3.png` | RawTherapee Film Simulation Collection (v2015-09-20) — Pat David, Pavlov Dmitry, Michael Ezra | **CC BY-SA 4.0** |
| `polaroid_exp.cube` (`polaroid_exp`) | `Polaroid Time Zero (Expired) Cold 3 -.png` | RawTherapee Film Simulation Collection (v2015-09-20) — Pat David, Pavlov Dmitry, Michael Ezra | **CC BY-SA 4.0** |
| `faded_film.cube` (`faded_film`) | `Agfa Vista 200.png` | RawTherapee Film Simulation Collection (v2015-09-20) — Pat David, Pavlov Dmitry, Michael Ezra | **CC BY-SA 4.0** |

*Trademark Notice*: Film brand names (*Kodak*, *Tri-X*, *Polaroid*, *Agfa*) are trademarks of their respective owners and are used purely to describe the color response approximated by these independent community profiles.

## 2. Fonts

| Font | Package / Path | Authors | License |
| --- | --- | --- | --- |
| **Inter** | `fonts-inter` (`/usr/share/fonts/opentype/inter/`) | Rasmus Andersson & The Inter Project Authors | **SIL OFL 1.1 / Apache-2.0** |
| **JetBrains Mono** | `fonts-jetbrains-mono` (`/usr/share/fonts/truetype/jetbrains-mono/`) | JetBrains s.r.o. (Philipp Nurullin) | **Apache-2.0** |
| **Kristi** (Polaroid handwritten date caption) | `fonts-kristi` (`/usr/share/fonts/truetype/kristi/Kristi.ttf`) | Birgit Pulk | **SIL OFL 1.1** |
| **DejaVu** (fallback) | `fonts-dejavu-core` | DejaVu Fonts Team | **Bitstream Vera / Public Domain** |

## 3. Core Software & System Libraries

- **Raspberry Pi OS / Debian Trixie** (`libcamera`, `rpicam-apps`, `python3-picamera2`) — LGPL-2.1+ / BSD-2-Clause
- **Pygame / SDL2** (`python3-pygame`, `libsdl2`) — LGPL-2.1 / zlib
- **Pillow** (`python3-pil`) — HPND / MIT-CMU
- **NumPy** (`python3-numpy`) — BSD-3-Clause
- **PyYAML** — MIT
- **rclone** — MIT
