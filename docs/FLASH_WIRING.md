# Flash wiring

RetroCam's "flash" is a continuous light that is switched on for at most 2 s
around the exposure, with at least 2 s off between firings. Pick a driver in
`config/flash.yaml` (`driver:`). Test with:

```
cd ~/retrocam && PYTHONPATH=src python3 -m retrocam.flash test   # one 0.5 s firing
cd ~/retrocam && PYTHONPATH=src python3 -m retrocam.flash off
```

> **Never connect a GPIO pin straight to a light's button pad or LED.**
> The Pi's pins are 3.3 V, about 16 mA at most, with no protection. A torch's button
> pad can sit at battery voltage or switch a negative rail, and an LED draws far
> more than a pin can give. Always go through a transistor/MOSFET or an
> optocoupler, as below. Wire with the Pi powered off.

Pins are BCM numbers. The defaults leave the camera, display and I2C pins free:

| Use | BCM | Physical pin |
|---|---|---|
| `gpio_led` | GPIO 17 | 11 |
| `button` | GPIO 27 | 13 |
| Ground | GND | 9, 14, 20 or 25 |

## Option A: LED through a logic-level MOSFET (`driver: gpio_led`)

For a bare high-power LED or an LED board with its own supply.

```
                     +V (LED supply, e.g. 5 V)
                          |
                    [current limit / LED driver]
                          |
                         LED
                          |
                       Drain
GPIO17 ---[ 100 Ω ]--- Gate      N-channel logic-level MOSFET
             |         Source      (e.g. AO3400, IRLZ44N, IRLML6344)
          [ 100 kΩ ]   |
             |         |
GND  --------+---------+------- supply GND (common with the Pi's GND)
```

- The **100 kΩ pull-down** holds the gate low, so the light stays **off** while
  the Pi boots, when the app has crashed, and when the Pi is unpowered.
- The MOSFET must switch fully at 3.3 V on the gate (it must be "logic level";
  check its R<sub>DS(on)</sub> at V<sub>GS</sub> = 2.5 V). A plain IRF540 will not.
- Never drive a power LED without its current limit (a resistor or constant-current driver).
- An NPN transistor (2N2222, BC337) with a 1 kΩ base resistor and a 10 kΩ pull-down also
  works for loads up to about 300 mA.
- `active_high: true` (GPIO high = light on).

## Option B: a torch's own button, through an optocoupler (`driver: button`)

For a battery torch, ring light or video light with a push button. The
optocoupler "presses" the button and keeps the torch's circuit fully isolated
from the Pi.

```
 Pi side                                      Torch side (isolated)
                 PC817 / 4N35 optocoupler
GPIO27 --[ 330 Ω ]--> 1 Anode       Collector 4 ---- button pad A
                      2 Cathode     Emitter   3 ---- button pad B
GND ------------------'
GPIO27 --[ 100 kΩ ]-- GND   (pull-down: never "pressed" at boot or after a crash)
```

1. With a multimeter, find which button pad is more positive (pad A) while the
   torch is on. The collector goes to the more positive pad, the emitter to the other.
2. If the torch doesn't react, the button may switch a high-current line
   directly; then the optocoupler is too weak. Use a small relay module with its
   own transistor driver, or the MOSFET option on the torch's LED instead.
3. Measure the torch's behaviour and set `config/flash.yaml`:
   - `press_ms` (about 80): how long one press is held.
   - `on_presses`: presses from off to the brightness you want. Many torches cycle
     high → low → strobe → off.
   - `off_action`: `press` (then `off_presses` more presses) or `hold` (one long
     press of `off_hold_ms`, for torches that switch off on a long press).
   - `settle_ms`: how long the torch takes to reach full brightness.
4. The app tracks whether the torch is on in `flash_state.json` in the app's
   `data_dir` (`~/.local/share/retrocam/`), because the Pi can't see the torch. If you press the torch's
   button by hand, the two get out of step: switch the torch off by hand and run
   `python3 -m retrocam.flash off` once.

## How the light is kept off

1. At app start, the flash controller forces the light off.
2. `systemctl stop` / restart (SIGTERM): the light goes off at once, then the app stops.
3. Uncaught errors in any thread, and normal exit: off.
4. Hard crash or kill: the service's `ExecStopPost` runs `python3 -m retrocam.flash off`.
5. Hardware: the pull-down keeps the light off whenever the pin isn't driven.
6. While firing, a 2 s watchdog timer switches the light off even if the capture hangs.

## Modes

| Mode | When it fires | Exposure |
|---|---|---|
| Off | never | normal |
| Auto | scene darker than `auto_lux_below`, or live view needs gain ≥ `auto_gain_above` | auto exposure adapts to the light first |
| On | every shot | auto exposure adapts to the light first |
| Fill | every shot | kept at the exposure metered *before* the light came on, to lift faces and shadows without darkening the background |

Sequence: light on → wait for auto exposure to settle (On/Auto, up to
`ae_settle_max_ms`, never past 1.3 s) → capture → light off. Each photo's
sidecar records `camera.flash`: mode, whether it fired and why, on-time, AE
wait, capture time and any cooldown wait.
