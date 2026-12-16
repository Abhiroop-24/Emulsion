# RetroCam Third-Party Credits & Licensing Record

## 1. Film Simulation LUT Presets (`assets/luts/*.cube`)

All shipped 3D `.cube` files (`LUT_3D_SIZE 13`) were downloaded from [G'MIC Color Presets](https://gmic.eu/color_presets/) and verified back to their upstream source collections. Only LUT files with a verified explicit **CC BY-SA 4.0** open license (Pat David / RawTherapee Film Simulation Collection v2015-09-20, contributors Pat David, Pavlov Dmitry, Michael Ezra) are bundled.

### Cleared & Bundled Presets (CC BY-SA 4.0)

Upstream license source: [patdavid.net Film Emulation Presets](https://patdavid.net/2013/08/film-emulation-presets-in-gmic-gimp/) and RawTherapee Film Simulation Collection (`README.txt`: `CC BY-SA 4.0`). Preset labels follow the film each look emulates; the table maps each one to its source:

| RetroCam Label (`config/presets.yaml`) | Upstream G'MIC Pack | Original Preset Name | Local Asset | License |
| --- | --- | --- | --- | --- |
| Px-680 (`instant600`) | `Films: Instant [Consumer]` | Polaroid Px-680 | `polaroid_px-680.cube` | CC BY-SA 4.0 |
| Px-680 Warm (`instant600_warm`) | `Films: Instant [Consumer]` | Polaroid Px-680 Warm | `polaroid_px-680_warm.cube` | CC BY-SA 4.0 |
| Px-680 Cold (`instant600_cold`) | `Films: Instant [Consumer]` | Polaroid Px-680 Cold | `polaroid_px-680_cold.cube` | CC BY-SA 4.0 |
| Px-70 (`instant_sx_dream`) | `Films: Instant [Consumer]` | Polaroid Px-70 | `polaroid_px-70.cube` | CC BY-SA 4.0 |
| Px-70 Warm (`instant_sx_warm`) | `Films: Instant [Consumer]` | Polaroid Px-70 Warm | `polaroid_px-70_warm.cube` | CC BY-SA 4.0 |
| Px-70 Cold (`instant_sx_cold`) | `Films: Instant [Consumer]` | Polaroid Px-70 Cold | `polaroid_px-70_cold.cube` | CC BY-SA 4.0 |
| Time Zero Expired (`time_zero_exp`) | `Films: Instant [Consumer]` | Polaroid Time Zero Expired | `polaroid_time_zero_expired.cube` | CC BY-SA 4.0 |
| Time-Zero Cold (`time_zero_cold`) | `Films: Instant [Consumer]` | Polaroid Time Zero Expired Cold | `polaroid_time_zero_expired_cold.cube` | CC BY-SA 4.0 |
| Peel-100 Warm (`peel_100_warm`) | `Films: Instant [Consumer]` | Polaroid Px-100uv+ Warm | `polaroid_px-100uv+_warm.cube` | CC BY-SA 4.0 |
| Peel-100 Cold (`peel_100_cold`) | `Films: Instant [Consumer]` | Polaroid Px-100uv+ Cold | `polaroid_px-100uv+_cold.cube` | CC BY-SA 4.0 |
| 669 (`pack_669`) | `Films: Instant [Pro]` | Polaroid 669 | `polaroid_669.cube` | CC BY-SA 4.0 |
| 690 (`pack_690`) | `Films: Instant [Pro]` | Polaroid 690 | `polaroid_690.cube` | CC BY-SA 4.0 |
| Fp-100c (`peel_classic`) | `Films: Instant [Pro]` | Fuji Fp-100c | `fuji_fp-100c.cube` | CC BY-SA 4.0 |
| Peel Negative (`peel_negative`) | `Films: Instant [Pro]` | Fuji Fp-100c Negative | `fuji_fp-100c_negative.cube` | CC BY-SA 4.0 |
| Polachrome (`instant_slide`) | `Films: Slide [Color]` | Polaroid Polachrome | `polaroid_polachrome.cube` | CC BY-SA 4.0 |
| B&W 665 (`peel_bw_665`) | `Films: Instant [Pro]` | Polaroid 665 | `polaroid_665.cube` | CC BY-SA 4.0 |
| B&W 664 (`mono_664`) | `Films: Black and White` | Polaroid 664 | `polaroid_664.cube` | CC BY-SA 4.0 |
| B&W 667 (`mono_667`) | `Films: Black and White` | Polaroid 667 | `polaroid_667.cube` | CC BY-SA 4.0 |
| B&W 672 (`mono_672`) | `Films: Black and White` | Polaroid 672 | `polaroid_672.cube` | CC BY-SA 4.0 |
| Fp-3000b (`hi_iso_mono`) | `Films: Instant [Pro]` | Fuji Fp-3000b Hc | `fuji_fp-3000b_hc.cube` | CC BY-SA 4.0 |
| Expired Polaroid (`expired_instant`), fallback | `Films: Instant [Consumer]` | Polaroid Time Zero Expired (+ RetroCam procedural chemistry/fade) | `polaroid_time_zero_expired.cube` | CC BY-SA 4.0 |
| Faded Analog (`faded_analog`), fallback | `Films: Negative [Color]` | Agfa Vista 200 (+ RetroCam procedural fade) | `agfa_vista_200.cube` | CC BY-SA 4.0 |
| Faded Vivid (`faded_vivid`) | `Films: Negative [Color]` | Agfa Ultra Color 100 (+ RetroCam procedural fade) | `agfa_ultra_color_100.cube` | CC BY-SA 4.0 |
| Smooth Fade (`smooth_fade`) | `Films: Slide [Color]` | Fuji Astia 100F (+ RetroCam procedural fade) | `fuji_astia_100f.cube` | CC BY-SA 4.0 |
| Tri-X 400 (`classic_400`) | `Films: Black and White` | Kodak Tri-X 400 | `kodak_tri-x_400.cube` | CC BY-SA 4.0 |
| T-Max 400 (`fine_grain_400`) | `Films: Black and White` | Kodak T-Max 400 | `kodak_t-max_400.cube` | CC BY-SA 4.0 |
| Ortho 25 (`ortho_25`) | `Films: Black and White` | Rollei Ortho 25 | `rollei_ortho_25.cube` | CC BY-SA 4.0 |
| Infrared Mono (`infrared_mono`) | `Films: Black and White` | Rollei IR 400 | `rollei_ir_400.cube` | CC BY-SA 4.0 |
| Warm Portrait 400 (`warm_portrait_400`) | `Films: Negative [Old]` | Kodak Portra 400 VC | `kodak_portra_400_vc.cube` | CC BY-SA 4.0 |
| Punchy Slide 50 (`punchy_slide_50`) | `Films: Slide [Color]` | Fuji Velvia 50 | `fuji_velvia_50.cube` | CC BY-SA 4.0 |

### User-Fetched LUTs (never bundled)

`Expired Polaroid`, `Faded Analog`, `Pink Fade` and `Faux Infrared` use G'MIC presets
`expired_polaroid`, `faded_analog`, `pink_fade` and `faux_infrared` from the G'MIC
"Others" pack (https://gmic.eu/color_presets/) **when you have fetched them** into
`./luts` with `tools/gmic_presets.py`. That pack has no explicit redistribution licence,
so the files are gitignored and stay on your own device. Credit: the G'MIC project
(David Tschumperlé et al., GREYC) and the pack's community contributors. Without them,
each preset uses the bundled fallback above or original RetroCam code.

### Original RetroCam LUT Code

`builtin:faux_ir` (Faux Infrared fallback) is a channel-mix LUT generated in
`src/retrocam/looks/lut.py`; no third-party data.

### Procedural-Only Presets (Original RetroCam Code — No External LUT)

`Expired Fade`, `Pink Fade`, `Digicam 2003`, `Disposable Flash`, and `Y2K Compact` use original procedural tone/color curves and seeded artifact DSP written for RetroCam.

### Packs Inspected & Excluded During License Verification

The following G'MIC LUT packs were inspected upstream and **excluded** because no explicit OSI or Creative Commons redistribution license was found at the source:
- **G'MIC `"Others"`** (`expired_polaroid`, `expired_fade`, `faded_analog`, `faded_vivid`, `pink_fade`, `smooth_fade`, `faux_infrared`): anonymous/mixed community origin inside G'MIC (`author=0`), no explicit upstream license. Replaced cleanly with RetroCam's procedural DSP + CC BY-SA 4.0 LUTs (`Polaroid Time Zero Expired`, `Agfa Vista 200`, `Agfa Ultra Color 100`, `Fuji Astia 100F`, `Rollei IR 400`).
- **Stuart Sowerby `Films: Fuji XTrans III`** (`blog.sowerby.me`): carries `© Stuart Sowerby` without an explicit CC/open license.
- **Juan Melara `Films: Print Films`** (`juanmelara.com.au`): free blog download without a formal permissive license statement.

*Trademark Disclaimer*: Film names and brands (*Polaroid*, *Kodak*, *Fuji*, *Agfa*, *Rollei*, *Tri-X*, *T-Max*, *Portra*, *Velvia*, *Polachrome*) belong to their respective trademark holders. RetroCam uses them only to describe which film a look emulates; it is not affiliated with or endorsed by them.

---

## 2. Fonts & Software Stack

| Component | Package / Source | Authors / License |
| --- | --- | --- |
| **Inter** | `fonts-inter` | Rasmus Andersson — **SIL OFL 1.1 / Apache-2.0** |
| **JetBrains Mono** | `fonts-jetbrains-mono` | JetBrains s.r.o. — **Apache-2.0** |
| **Kristi** (handwritten caption) | `fonts-kristi` | Birgit Pulk — **SIL OFL 1.1** |
| **DejaVu** (fallback) | `fonts-dejavu-core` | DejaVu Fonts Team — **Bitstream Vera / Public Domain** |
| **libcamera / picamera2 / Pillow / NumPy / Pygame / rclone** | Debian Trixie packages | LGPL-2.1+ / HPND / BSD-3-Clause / MIT |
