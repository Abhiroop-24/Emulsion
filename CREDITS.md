# RetroCam Third-Party Credits & Licensing Record

## 1. Film Simulation LUT Presets (`assets/luts/*.cube`)

All shipped 3D `.cube` files (`LUT_3D_SIZE 13`) were downloaded from [G'MIC Color Presets](https://gmic.eu/color_presets/) and verified back to their upstream source collections. Only LUT files with a verified explicit **CC BY-SA 4.0** open license (Pat David / RawTherapee Film Simulation Collection v2015-09-20, contributors Pat David, Pavlov Dmitry, Michael Ezra) are bundled.

### Cleared & Bundled Presets (CC BY-SA 4.0)

Upstream license source: [patdavid.net Film Emulation Presets](https://patdavid.net/2013/08/film-emulation-presets-in-gmic-gimp/) and RawTherapee Film Simulation Collection (`README.txt`: `CC BY-SA 4.0`). UI labels in RetroCam are strictly neutral; original film-stock names appear below for attribution only:

| RetroCam Neutral Label (`config/presets.yaml`) | Upstream G'MIC Pack | Original Preset Name | Local Asset | License |
| --- | --- | --- | --- | --- |
| Instant 600 (`instant600`) | `Films: Instant [Consumer]` | Polaroid Px-680 | `polaroid_px-680.cube` | CC BY-SA 4.0 |
| Instant 600 Warm (`instant600_warm`) | `Films: Instant [Consumer]` | Polaroid Px-680 Warm | `polaroid_px-680_warm.cube` | CC BY-SA 4.0 |
| Instant 600 Cold (`instant600_cold`) | `Films: Instant [Consumer]` | Polaroid Px-680 Cold | `polaroid_px-680_cold.cube` | CC BY-SA 4.0 |
| Instant SX Dream (`instant_sx_dream`) | `Films: Instant [Consumer]` | Polaroid Px-70 | `polaroid_px-70.cube` | CC BY-SA 4.0 |
| Instant SX Warm (`instant_sx_warm`) | `Films: Instant [Consumer]` | Polaroid Px-70 Warm | `polaroid_px-70_warm.cube` | CC BY-SA 4.0 |
| Instant SX Cold (`instant_sx_cold`) | `Films: Instant [Consumer]` | Polaroid Px-70 Cold | `polaroid_px-70_cold.cube` | CC BY-SA 4.0 |
| Time-Zero Expired (`time_zero_exp`) | `Films: Instant [Consumer]` | Polaroid Time Zero Expired | `polaroid_time_zero_expired.cube` | CC BY-SA 4.0 |
| Time-Zero Cold (`time_zero_cold`) | `Films: Instant [Consumer]` | Polaroid Time Zero Expired Cold | `polaroid_time_zero_expired_cold.cube` | CC BY-SA 4.0 |
| Peel-100 Warm (`peel_100_warm`) | `Films: Instant [Consumer]` | Polaroid Px-100uv+ Warm | `polaroid_px-100uv+_warm.cube` | CC BY-SA 4.0 |
| Peel-100 Cold (`peel_100_cold`) | `Films: Instant [Consumer]` | Polaroid Px-100uv+ Cold | `polaroid_px-100uv+_cold.cube` | CC BY-SA 4.0 |
| Pack 669 (`pack_669`) | `Films: Instant [Pro]` | Polaroid 669 | `polaroid_669.cube` | CC BY-SA 4.0 |
| Pack 690 (`pack_690`) | `Films: Instant [Pro]` | Polaroid 690 | `polaroid_690.cube` | CC BY-SA 4.0 |
| Peel Classic (`peel_classic`) | `Films: Instant [Pro]` | Fuji Fp-100c | `fuji_fp-100c.cube` | CC BY-SA 4.0 |
| Peel Negative (`peel_negative`) | `Films: Instant [Pro]` | Fuji Fp-100c Negative | `fuji_fp-100c_negative.cube` | CC BY-SA 4.0 |
| Instant Slide (`instant_slide`) | `Films: Slide [Color]` | Polaroid Polachrome | `polaroid_polachrome.cube` | CC BY-SA 4.0 |
| Peel B&W 665 (`peel_bw_665`) | `Films: Instant [Pro]` | Polaroid 665 | `polaroid_665.cube` | CC BY-SA 4.0 |
| Mono 664 (`mono_664`) | `Films: Black and White` | Polaroid 664 | `polaroid_664.cube` | CC BY-SA 4.0 |
| Mono 667 (`mono_667`) | `Films: Black and White` | Polaroid 667 | `polaroid_667.cube` | CC BY-SA 4.0 |
| Mono 672 (`mono_672`) | `Films: Black and White` | Polaroid 672 | `polaroid_672.cube` | CC BY-SA 4.0 |
| Hi-ISO Mono (`hi_iso_mono`) | `Films: Instant [Pro]` | Fuji Fp-3000b Hc | `fuji_fp-3000b_hc.cube` | CC BY-SA 4.0 |
| Expired Instant (`expired_instant`) | `Films: Instant [Consumer]` | Polaroid Time Zero Expired (+ RetroCam procedural chemistry/fade) | `polaroid_time_zero_expired.cube` | CC BY-SA 4.0 |
| Faded Analog (`faded_analog`) | `Films: Negative [Color]` | Agfa Vista 200 (+ RetroCam procedural fade) | `agfa_vista_200.cube` | CC BY-SA 4.0 |
| Faded Vivid (`faded_vivid`) | `Films: Negative [Color]` | Agfa Ultra Color 100 (+ RetroCam procedural fade) | `agfa_ultra_color_100.cube` | CC BY-SA 4.0 |
| Smooth Fade (`smooth_fade`) | `Films: Slide [Color]` | Fuji Astia 100F (+ RetroCam procedural fade) | `fuji_astia_100f.cube` | CC BY-SA 4.0 |
| Classic 400 (`classic_400`) | `Films: Black and White` | Kodak Tri-X 400 | `kodak_tri-x_400.cube` | CC BY-SA 4.0 |
| Fine Grain 400 (`fine_grain_400`) | `Films: Black and White` | Kodak T-Max 400 | `kodak_t-max_400.cube` | CC BY-SA 4.0 |
| Ortho 25 (`ortho_25`) | `Films: Black and White` | Rollei Ortho 25 | `rollei_ortho_25.cube` | CC BY-SA 4.0 |
| Infrared Mono (`infrared_mono`) | `Films: Black and White` | Rollei IR 400 | `rollei_ir_400.cube` | CC BY-SA 4.0 |
| Warm Portrait 400 (`warm_portrait_400`) | `Films: Negative [Old]` | Kodak Portra 400 VC | `kodak_portra_400_vc.cube` | CC BY-SA 4.0 |
| Punchy Slide 50 (`punchy_slide_50`) | `Films: Slide [Color]` | Fuji Velvia 50 | `fuji_velvia_50.cube` | CC BY-SA 4.0 |

### Procedural-Only Presets (Original RetroCam Code — No External LUT)

`Expired Fade`, `Pink Fade`, `Digicam 2003`, `Disposable Flash`, and `Y2K Compact` use original procedural tone/color curves and seeded artifact DSP written for RetroCam.

### Packs Inspected & Excluded During License Verification

The following G'MIC LUT packs were inspected upstream and **excluded** because no explicit OSI or Creative Commons redistribution license was found at the source:
- **G'MIC `"Others"`** (`expired_polaroid`, `expired_fade`, `faded_analog`, `faded_vivid`, `pink_fade`, `smooth_fade`, `faux_infrared`): anonymous/mixed community origin inside G'MIC (`author=0`), no explicit upstream license. Replaced cleanly with RetroCam's procedural DSP + CC BY-SA 4.0 LUTs (`Polaroid Time Zero Expired`, `Agfa Vista 200`, `Agfa Ultra Color 100`, `Fuji Astia 100F`, `Rollei IR 400`).
- **Stuart Sowerby `Films: Fuji XTrans III`** (`blog.sowerby.me`): carries `© Stuart Sowerby` without an explicit CC/open license.
- **Juan Melara `Films: Print Films`** (`juanmelara.com.au`): free blog download without a formal permissive license statement.

*Trademark Disclaimer*: Film brand names (*Polaroid*, *Kodak*, *Fuji*, *Agfa*, *Rollei*, *Tri-X*, *Portra*, *Velvia*) belong to their respective trademark holders and appear strictly in attribution tables for descriptive identification, never in the RetroCam user interface.

---

## 2. Fonts & Software Stack

| Component | Package / Source | Authors / License |
| --- | --- | --- |
| **Inter** | `fonts-inter` | Rasmus Andersson — **SIL OFL 1.1 / Apache-2.0** |
| **JetBrains Mono** | `fonts-jetbrains-mono` | JetBrains s.r.o. — **Apache-2.0** |
| **Kristi** (handwritten caption) | `fonts-kristi` | Birgit Pulk — **SIL OFL 1.1** |
| **DejaVu** (fallback) | `fonts-dejavu-core` | DejaVu Fonts Team — **Bitstream Vera / Public Domain** |
| **libcamera / picamera2 / Pillow / NumPy / Pygame / rclone** | Debian Trixie packages | LGPL-2.1+ / HPND / BSD-3-Clause / MIT |
