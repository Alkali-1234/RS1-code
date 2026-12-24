# Shake table — firmware + CLI

```
../eureka/data/elcentro_NS.csv input record (t s, a g; dt 0.02 s), shared with eureka/
tools/prep_motion.py          record -> firmware/src/motion_profile.h + data/motion_1khz.csv
firmware/                     ESP32 firmware (PlatformIO)
cli/shake.py                  setup / jog / menu;  cli/log_run.py  run + run record
tools/analyze_run.py          measured vs command, FPS prediction, camera comparison
tools/track_slider.py         OpenCV slider tracking from a phone video
runs/                         run records (created by log_run.py)
```

The accelerometer (ADXL345) and the load cell (HX711) are not part of the shake table firmware or CLI;
they are handled separately. The load cell has its own controller, in `../friction_test/`.

## Python environment (laptop)

```sh
python3 -m venv .venv && source .venv/bin/activate      # in the repo root
pip install -r cli/requirements.txt -r tools/requirements.txt platformio
```

## 1. Make the motion profile (already done; redo only if the processing changes)

```sh
python tools/prep_motion.py      # prints stroke / v_max / a_max, asserts limits, writes the header
```

Current result (HP 0.3 Hz): stroke 236.5 mm (+107.8 / −128.6 mm about start, rail 264.4 … 500.8 mm with
`start_mm` 393), v_max 0.503 m/s, a_max 0.590 g, peak 21 µsteps/ms, 46.18 s (5 s still, 31.2 s record,
10 s still). The detrended displacement is faded in and out over the zero pads (smoothstep), so the table
starts and ends at rest exactly at the start position; the record itself is unchanged.
Plot: `data/motion_prep.png`. After re-running it, re-flash the firmware.

## 2. Flash the ESP32 (PlatformIO)

```sh
cd firmware
pio run -t upload          # builds and flashes (hold BOOT if upload stalls at "Connecting...")
```

Host test of the playback code (no hardware; compiles `src/*.cpp` against mocks and runs the
step queue in simulated time):

```sh
cd firmware/test/host
c++ -std=c++17 -O2 -I mock -I ../../src test_playback.cpp ../../src/*.cpp -o /tmp/test_playback && /tmp/test_playback
```

Source layout: `main.cpp` lists the files and what runs on which core; each header starts with an
explanation (`motor.h`, `playback.h`, `command_handler.h`, ...).

## 3. Setup (every power-up / after an E-stop)

```sh
cd cli
python shake.py            # menu; or: python shake.py setup
```

`python shake.py --help` lists the one-shot commands (`status`, `jog 10`, `set start_mm 393`, `term`,
`run 25`, `sine 1 10 5`, `live`, ...).

### Setup flow (menu option 1)

1. **Direction test** — motor off, you put the carriage mid-rail. The table moves +20 mm
   and you say whether it went left or right. If left, `dir_inv` is flipped and saved in the
   ESP32's flash; a second +20 mm move confirms it now goes RIGHT (motor is always on the LEFT).
2. **Left reference** — motor off, you slide the carriage to the far left and back it off
   ≈ 10 mm (not touching the motor block). You can also type small jogs (`-3`, `2`, or `-3 5` with a velocity) or `f`
   to free the motor again. Enter = this spot is `ref_mm` (default 110 mm rail coordinate).
3. **Move to start** — after you confirm, it moves right to `start_mm` (default 393 mm) at
   `move_speed` (50 mm/s) and holds there.

There are **no limit switches**: position safety is the manual reference plus the soft limits
`min_mm`/`max_mm` (default 105–560 mm), so a wrong `ref_mm` shifts everything. Ctrl+C in the
CLI or the E-stop stops a move.

The reference is lost whenever the motor is disabled, the E-stop is
pressed (firmware can't detect this one: re-run setup), or the ESP32 restarts.

**Force the reference** (menu option 9, or `python shake.py setref [MM]`): declares that the carriage is
at x = `MM` (default `ref_mm`) right now, with no direction test or motion, and powers the motor. A wrong
value shifts the soft limits by the same amount.

### Jog (menu option 3)

Type `distance [velocity]`: distance in mm (+ = right, - = left), velocity in mm/s. `-30 50` moves 30 mm
left at 50 mm/s. Without a velocity the `jog_speed` setting is used. The firmware limits the velocity to
0.5–150 mm/s, and to 20 mm/s (±100 mm) before the reference is set; the CLI prints the velocity used.
One-shot form: `python shake.py jog -30 50`.

## 4. Runs

Menu `s` = sine test, `r` = El Centro. Or directly:

```sh
python log_run.py --sine 0.5 10 5     # low-amplitude sine first, with the deck on
python log_run.py --sine 1.5 70 5     # full-speed check: 0.66 m/s, 0.63 g (bring-up step 3)
python log_run.py --pct 25            # then El Centro at 25 %, 50 %, 100 %
python log_run.py --pct 100
```

### Live view (for the demonstration)

```sh
python shake.py live                  # menu + browser page with the carriage position
python shake.py --live run 100        # or add --live to any command (also log_run.py --live)
```

The CLI serves a page at `http://127.0.0.1:8765/` (next free port if taken) and opens it. The page shows
the displacement from the start position as a big number, a to-scale side view of the table with
the deck moving between the soft limits, and displacement vs time with the commanded motion dashed behind
it. It works offline (no internet needed at the venue). The page lives only as long as the CLI: keep the
program running. Positions come from the firmware's step counter (the commanded = executed position, not a
measurement). The CLI polls `status` about every 30–50 ms. No firmware change is needed.

Without the ESP32 (rehearsing, or if the table fails on the day):

```sh
python shake.py view                  # commanded El Centro at 100 %, in real time ("Preview (no table)")
python shake.py view --pct 50         # or --sine 1.5 70 5
python shake.py view runs/<run>.csv   # replay a recorded CSV ("Replay (recorded)"), command dashed behind it
python shake.py view --loop ...       # repeat until Ctrl+C
```

The page says "Preview" or "Replay" so it can't be mistaken for the live table. The rail drawing uses the
firmware's default config (start 393 mm, soft limits 105–560 mm; `--start-mm` changes the start). The table CLI
doesn't write CSVs; replaying needs one with the columns `t_s,ax_g,ay_g,az_g,seg,pos_mm` from elsewhere. The commanded overlay is left out if the run used another
profile than `data/motion_1khz.csv`.

At the bottom of the page, the **high-pass filter panel** (`cli/filter_lab.py`, needs scipy) has a cutoff
slider (0.02–2 Hz) and an order selector. It plots the original displacement (no high-pass) against the
filtered table command, then the part the filter removes, then the acceleration (the record
scaled to 0.6 g against the table command, with their correlation). It lists the stroke against the soft
limits, the slow sway (< 1 Hz) and the shaking (> 1 Hz), and the FPS simulator's u_max and a_max.
"Write this profile" does what `tools/prep_motion.py --hp-hz F --hp-order N` does: it rewrites
`motion_profile.h`, `motion_1khz.csv` and the plot, and refuses if the motion leaves the soft limits. The
ESP32 plays the new profile only after `pio run -t upload`, which resets the reference, so run Setup
again. The panel's requests are refused while the table is moving.

Each run checks: referenced, at `start_mm` (offers to move there), the whole motion inside the soft
limits, the profile CRC on the ESP32 matches `data/motion_1khz.csv`. **Ctrl+C once = decelerated stop**
(6 m/s², ≈ 25 mm from full speed; the reference is kept), **twice = abort** (motor off, reference lost).
The E-stop is always the last resort; after it, re-run setup.

Each run writes `runs/<stamp>_<name>.json`: the command, the firmware's replies and end-of-run counters
(`underruns` should be 0) and the profile CRC.

## 5. Analysis

These tools need a run CSV (`t_s,ax_g,ay_g,az_g,seg,pos_mm`) with the measured deck acceleration, which
the table CLI no longer writes.

```sh
python tools/analyze_run.py runs/<run>.csv
```

Prints/plots command vs measured deck acceleration (gain, lag, RMS error), executed vs commanded position,
double-integrated acceleration vs executed position, and the FPS simulator (R 0.9941 m, μs 0.12, μk 0.10,
dt 0.002 s) driven by the commanded and by the **measured** deck acceleration. Writes
`<run>_analysis.png` and `<run>_fps.csv`.

Camera: tripod on the floor (not on the deck), rail horizontal in the image, a coloured sticker on the
slider (S) and one on the dish rim (D), roughly the same distance from the camera; start recording before
`run`. Then:

```sh
python tools/track_slider.py VIDEO.mp4 --run runs/<run>.csv --pick     # click S, then D, any key
python tools/analyze_run.py runs/<run>.csv --track VIDEO_track.csv
```

The tracker needs no ruler or clap: D moves with the deck, so fitting D against the logged deck position
gives the video→run time offset and the px/mm scale (check: correlation ≥ 0.98, deck residual ≈ 1 mm).

## Serial protocol (460800 baud, one line per command)

| Command | Reply |
|---|---|
| `ping` | `OK pong fw=…` |
| `status` | `OK en= ref= run= play= pos_mm= dir_inv=` |
| `config` / `set <key> <val>` | `OK dir_inv= ref_mm= start_mm= min_mm= max_mm= jog_speed= move_speed= accel=` |
| `jog <mm> [speed]` | `OK target_mm= speed=` then `EVT done pos_mm=…` (unreferenced: ±100 mm, ≤ 20 mm/s) |
| `move <rail_mm> [speed]`, `start [speed]` | same; needs a reference, checks `min_mm`/`max_mm` |
| `setref [rail_mm]` | sets current spot to `ref_mm` (or the given value), enables the motor |
| `run [pct]` | El Centro at pct % (default 100). Needs reference, at `start_mm`, motion inside the soft limits. `OK run src= pct= n_ms= crc= lo_mm= hi_mm=` |
| `sine <f_hz> <amp_mm> [cycles]` | sine about `start_mm`, smooth 2-cycle envelope, 1 s still before/after; ≤ 700 mm/s, ≤ 8000 mm/s². `OK sine f= amp_mm= cycles= n_ms= …` |
| `profile` | `OK name= n_ms= crc= min_mm= max_mm=` (flashed profile, unscaled) |
| `enable`, `disable`, `stop` (decelerate), `abort` (instant, motor off) | `OK` |

Async lines: `EVT ready fw=`, `EVT done`, `EVT abort reason=…` (`abort` stops instantly and sets EN
high), `EVT run_end reason=done|stop|limit|abort|fault ms= pos_mm= underruns=`.

### Playback internals

A task on core 0 converts each 1 ms profile segment into FastAccelStepper raw queue entries
(`addQueueEntry`): `n` steps evenly spaced over 16 000 ticks, rounding carried into the next segment, so
there is no long-run timing drift. A direction change starts its segment with a 200 µs pause (the library's
minimum command; the DRV8825 needs 650 ns DIR setup). About 12 ms are kept queued. `abort` during a run
doesn't call `forceStop()` (which would leave the queue ignoring raw commands): it cuts EN and stops
queueing.
