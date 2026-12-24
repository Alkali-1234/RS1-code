# Shake table for FPS isolator testing — project context

Handoff from a claude.ai planning session (18–22 Oct 2026). Read this first.

**23 Dec 2026, firmware 0.4.0:** the ADXL345 and HX711 code was removed from the table firmware and CLI;
both are handled separately (HX711: `../friction_test/`, its own controller). Jog takes distance and
velocity. Mentions of the accelerometer, `hx`, load logging and run CSVs below are history.

## Goal and deadline

- **Deadline: 23 Oct 2026.** Competition: EUREKA! ITB 2026 (physics). Team of three (A, K, K).
- Build a 1-axis stepper shake table that replays **El Centro 1940 NS scaled to 0.6 g PGA, in real time (no time scaling)** under a 3D-printed friction-pendulum (FPS) isolator prototype.
- Validation approach: log the deck's **measured** acceleration (ADXL345) and feed that measured motion into the FPS simulator. Compare predicted vs camera-tracked slider displacement (phone camera + OpenCV). The table does not need to reproduce El Centro perfectly; it needs to be measured.

## FPS prototype under test (already designed, treat as fixed)

- Spherical dish, R ≈ 994.1 mm. Slider Ø75 × 20 mm (PETG body, PTFE face). Dish is a PLA FDM print.
- μs = 0.12, μk = 0.10. u_cap = u_max = 90 mm, margin 10 mm. Dish diameter = 2 × (37.5 + 90 + 10) = 275 mm.
- Simulated under 0.6 g El Centro: u_max ≈ 90–91 mm, a_max ≈ 0.18–0.19 g (≈70% reduction).
- Simulator gotchas from earlier work: use dt ≤ 0.002 s (acceleration converges much slower than displacement with regularized friction); use exact max, not smooth-max, for peak metrics.

## Input record and motion requirements

- File: `elcentro_NS.csv` — two columns `t [s], a [g]`, dt = 0.02 s, 1559 rows, Peknold version, raw PGA 0.31882 g at t = 2.02 s. Scale factor to 0.6 g = 0.6 / 0.31882.
- Processing (decided): scale to 0.6 g → **4th-order Butterworth high-pass at 0.3 Hz, zero-phase (filtfilt)** → integrate twice (trapezoid) → remove linear drift from displacement → resample to 1 kHz with a cubic spline. Pad 5 s zeros before and ≥10 s after.
  - Changed from 0.1 Hz on 30 Oct 2026 for the demonstration: with 0.1 Hz the motion was dominated by slow sway (< 1 Hz part peaks ≈ 258 mm vs ≈ 36 mm of tremor > 1 Hz), so the shaking was hardly visible. With 0.3 Hz the sway is ≈ 111 mm and the tremor stays the same.
  - Avoid 0.15–0.2 Hz: simulated u_max reaches 94–95 mm, beyond the 90 mm u_cap. Avoid ≥ 0.5 Hz: that is the isolator's own frequency (T ≈ 2.0 s), and cutting there makes the isolator look better than it is.
- Resulting table motion (computed): **stroke 236.5 mm total (+107.8 / −128.6 mm about start, rail 264–501 mm), v_max 0.503 m/s, a_max 0.590 g**, duration ≈ 31 s of record. FPS sim on the command: u_max 83.3 mm, a_max 0.182 g. (0.1 Hz was: 411 mm, 0.661 m/s, 0.571 g, u_max 90.6 mm.)

## Mechanics (as designed; see build map)

- Rail: V-slot 2040, 700 mm, standing on its **narrow edge** (40 mm tall, 20 mm wide), bolted to an 18 mm plywood base (800 × 350) with 4 × M5×20 into T-nuts in the bottom slot (counterbored heads).
- Carriage: 2020V mini gantry plate, 4 V-wheels + eccentric spacers, built-in belt buckles, riding the 20 mm top face.
- Deck: 9 mm plywood 300 × 300 on a **36 mm riser** (2 × 18 mm strips) → deck underside ≈ 87 mm above base, clearing the motor (top ≈ 72 mm). Bolts: 4 × M5×60 through deck + riser + plate. Dish bolted to deck with 4 × M4.
- Belt: GT2 6 mm, steel core, **vertical loop**: top run locked in the plate buckles (≈ 57 mm above base), return run under the plate (≈ 41 mm). Motor and idler shafts are horizontal (shaft-up was ruled out: belt would need a 90° twist and the return run would hit the riser).
- Motor: NEMA17 17HS8401S (48 mm, ≈ 0.52 N·m, 2 A) on an L-bracket on a 27 mm block (18 + 9 mm offcuts). Drive pulley GT2 20T, 5 mm bore (metal "20T Hi Quality" from Rajacell on order; printed backup `GT2_20T_5mm_D_pulley.stl`, D-bore + M3 captive nut).
- Idler: GT2 20T toothed, 5 mm bore, on an M5 bolt. Either aluminium angle on a 36 mm block, or (simpler, suggested) a 54 mm stack of three 18 mm offcuts with a horizontal 5 mm hole at 51 mm; slotted screws for belt tension.
- Rail coordinate (x along rail, 0 = motor-end rail end, + toward idler): carriage-centre range used by the record ≈ **264 … 501 mm** (HP 0.3 Hz; was 120 … 531 mm at 0.1 Hz), start position ≈ **393 mm** (≈ 307 mm from the idler end). Positive record displacement = toward the idler.
- **No limit switches** (dropped 22 Oct 2026). Position is referenced manually: carriage pushed to the far left with ≈ 10 mm margin = `ref_mm`, then moved to the start position. Safety = soft limits in firmware + E-stop.
- Electronics on a separate 9 mm control panel beside the base (the deck sweeps almost the whole base).

## Electronics and pin map (final)

| Item | Detail |
|---|---|
| MCU | ESP32 DevKit V1 (WROOM, 30-pin), powered by USB from the laptop only |
| Driver | DRV8825 on a **Keyes 4988 carrier board** (red, "PLS USE 9V1A POWER") |
| PSU | 24 V 20 A switching supply; +V → E-stop (NC) → board 9V pin; −V → board GND |
| Board power header (4 pins) | 9V = motor supply (24 V is OK: board has no regulator, cap is 100 µF 50 V), GND, 5V = logic supply ← **ESP32 3V3**, 4th pin unverified (probably a second GND; confirm with continuity to the capacitor's striped leg) |
| Board signal header (3 pins) | **S = STEP ← GPIO25, D = DIR ← GPIO26, E = EN ← GPIO27** (EN active low). No GND on this header: ESP32 GND goes to the power-header GND |
| Microstepping | DIP 1·2·3 = MS1·MS2·MS3 = **ON·ON·OFF → 1/8 step** |
| Current limit | Vref = **0.8 V** (≈ 1.6 A with R100 sense resistors) |
| Motor | White 4-pin socket on the board (coil A → 1A/1B, coil B → 2A/2B; verify pairs ≈ 1.5–2 Ω) |
| ADXL345 (GY-291) | Under the deck, rigid M3 standoffs, X axis along the rail. **SPI**: VCC ← 3V3, GND, SCL/SCK ← GPIO18, SDO/MISO → GPIO19, SDA/MOSI ← GPIO23, CS ← GPIO5. 6-core flexible cable ≈ 1.2 m |
| HX711 load cell ADC | VCC ← 3V3, GND, DT → GPIO32, SCK ← GPIO33 (pins chosen in software, confirm against the wiring) |
| E-stop | 22 mm latching, NC contact in series with +24 V to the driver. Pressing it cuts motor power only; the ESP32 keeps running → firmware must re-home after an E-stop |

## Derived motion constants

- GT2 20T → **40 mm per motor revolution**. 200 full steps × 8 = 1600 µsteps/rev → **40 µsteps/mm** (0.025 mm/µstep).
- Peak step rate ≈ 0.503 m/s × 40 000 = **≈ 20 100 steps/s** (0.1 Hz profile: 26 400); peak acceleration ≈ 5.6 m/s² → ≈ 224 000 steps/s².
- Per 1 ms segment, the step delta never exceeds ≈ ±27 → an `int8_t` per millisecond is enough (≈ 45 kB for 45 s). Store as a generated C header or in LittleFS.
- Torque check: ≈ 0.13 N·m needed at ≈ 990 rpm; 48 mm NEMA17 at 24 V is adequate but test first (see below).

## Original work list (all implemented 23 Oct 2026, see Progress; kept for the requirements)

1. **Python preprocessor** (`prep_motion.py`): read `elcentro_NS.csv`, apply the processing chain above, output (a) a plot + summary (stroke, v_max, a_max, peak steps/s), (b) the 1 kHz position trajectory in µsteps relative to start, (c) per-ms `int8` step deltas as `motion_profile.h` (or a binary for LittleFS). Assert peak |Δ| per ms < 127 and stroke fits 120–531 mm.
2. **ESP32 firmware** (Arduino/PlatformIO):
   - Referencing: manual (no switches) — done, see Progress.
   - Playback: hardware-timer-driven step generation (e.g. FastAccelStepper raw queue, or an ISR with Bresenham per 1 ms segment). DRV8825 needs ≥ 1.9 µs STEP high/low and ≥ 650 ns DIR setup.
   - Safety: check the whole trajectory against the soft limits before playback; ramp to/from the start position gently.
   - Logging: ADXL345 over SPI at 800 or 1600 Hz, ±4 g full resolution, timestamped from the playback start; stream over USB serial at 460 800 baud (the board's CH340 garbles 921 600 on macOS) as binary; ≈ 46 kB/s budget.
   - Simple serial commands: `home`, `start`, `run`, `stop`, `jog ±mm`, `test sine f A`.
3. **Laptop logger** (`log_run.py`): capture serial → CSV `t, ax, ay, az, step_index`.
4. **Analysis**: integrate/compare measured deck acceleration with the command; run the FPS simulator on the measured input; compare with OpenCV-tracked slider displacement.

## Bring-up order (hardware)

1. Multimeter checks: PSU 24.0 V; ≈ 24 V across the board capacitor (stripe = −); E-stop drops it to 0 V; board 5V pin ≈ 3.3 V from the ESP32.
2. Insert the DRV8825 (power off, correct orientation), set Vref 0.8 V, then plug the motor in with power off.
3. Motor + belt with no deck: slow jogs, then the full-speed check (0.7 m/s, 6 m/s²) with ≈ 1.5 kg on the carriage. If it stalls: check Vref, belt tension, try 1/4 step to halve the step rate.
4. Add the deck and run a low-amplitude sine, then the scaled record at 25 %, 50 %, 100 %.

## Reference files from the planning session

- `shake_table_parts_list.xlsx` — Summary, Purchased (Tokopedia order, Rp 666 710), Remaining, Local stores.
- Build map (claude.ai artifact "Shake Table Build Map") — side view with fasteners, wiring diagram, top-view layout, wire list W1–W12. The Keyes board specifics above supersede its earlier generic driver-board labels.
- Shopping guide (claude.ai artifact "Shake Table Shopping Guide").
- `GT2_20T_5mm_D_pulley.stl` — printable backup pulley (PETG/PLA+, 0.12 mm layers, 4 walls, 100 % infill, no supports).

## Open items to verify on the real hardware

- 4th pin of the board's power header (continuity test).
- Belt-buckle height (≈ 57 mm assumed); shim motor/idler blocks to match.
- Return belt run clears the underside of the carriage plate.
- Coil-pair order on the board's motor socket.

## Progress (23 Oct 2026)

All software is written and tested off-hardware; **nothing has run on the real table yet**.

- `tools/prep_motion.py` → `firmware/src/motion_profile.h` (46 180 int8 deltas, CRC32 0x8e7bc020),
  `data/motion_1khz.csv`, `data/motion_prep.png`. Reproduces the planned numbers exactly (411.0 mm,
  0.661 m/s, 0.571 g, 27 µsteps/ms). Change vs. the plan: the linear detrend left x = −15.9 mm and a
  nonzero velocity at t = 0, so the detrended displacement is multiplied by a quintic smoothstep over the
  pads (record part unchanged). Commanded motion through the FPS sim: u_max 90.6 mm, a_max 0.190 g.
- Firmware 0.2.0: `run [pct]`, `sine f A [cycles]`, `adxl`, `profile`; playback task (core 0) feeds the
  FastAccelStepper raw queue per 1 ms (tick carry, 200 µs pause before DIR changes); ADXL345 SPI FIFO at
  1600 Hz, ±4 g, binary frames on serial; decelerated `stop` (6 m/s²), `abort` cuts EN without
  `forceStop()` (it would leave the raw queue ignoring commands; `clearStaleForceStop()` resets that flag
  before a run). Host test `firmware/test/host/test_playback.cpp` (mocks + simulated step queue) passes.
- `cli/log_run.py` (also menu `r`/`s` and `shake.py run|sine|adxl`): run + log → `runs/*.csv|json`.
- `tools/analyze_run.py`: sign/bias/lag/gain of the measured accel, FPS sim on command and measured
  input (uses `tools/fps_ref.py`, copied from `~/development/eureka/fps_ref.py`), `--track` comparison.
- `tools/track_slider.py`: two colour markers (slider, dish); time offset and px/mm come from fitting the
  dish marker to the logged deck position. Tested on synthetic data only.
- 30 Oct 2026: high-pass raised to 0.3 Hz (see above). Profile is now `elcentro_NS_0.6g_hp0.3`, CRC32
  0x1e38665f, 46 180 deltas, peak 21 µsteps/ms. The 23 Oct runs in `runs/` used the 0.1 Hz profile
  (CRC 0x8e7bc020) and no longer match `data/motion_1khz.csv`. `analyze_run.py` now uses a 0.3 Hz HP
  for its displacement comparison. The host test passes.
- 30 Oct 2026: live web view for the demo. `shake.py live` (menu) or `--live` on any command (also
  `log_run.py --live`). `cli/live_view.py` serves `cli/live.html` over HTTP + SSE (stdlib only, offline).
  It shows the carriage displacement, a to-scale side view and displacement vs time with the command overlaid.
  The position comes from ACC frames during runs. Without the ADXL, and during moves, the CLI polls `status`
  (`Table.poll_position`/`take_position`/`finish_polls` keep those replies away from `cmd()`).
  No firmware change. Tested only with a fake ESP32 (scratch script), not on the table yet.
  `shake.py view [RUN.csv] [--pct P | --sine F A C] [--loop]` (`cli/replay.py`) shows the same page with no
  ESP32: a preview of the commanded motion, or a replay of a logged run (`pos_mm` column). Default rail config.
- 30 Oct 2026: filter panel on the live page (`cli/filter_lab.py`, endpoints `/api/filter`, `/api/fps`,
  `POST /api/apply` in `live_view.py`; refused with 409 while the table moves). It shows original
  (no HP) vs filtered displacement, the removed part, acceleration (record vs command, correlation
  0.994 at 0.3 Hz), stats and the FPS sim. "Write" calls
  `prep_motion.generate()` (prep_motion is now `parser()`/`generate()`/`main()`; `build()` with `hp_hz=0`
  skips the filter). Reflash to play it. Lower cutoffs only add slow sway: the > 1 Hz shaking is ±36 mm at
  every cutoff. Below ≈ 0.1 Hz the motion leaves the 105–560 mm soft limits (0.08 Hz: 465 mm, no HP:
  454 mm, 0.05 Hz: 504 mm).
- 7 Nov 2026: load cell, firmware 0.3.0. `firmware/src/hx711.h` (interrupts off only in the SCK-high phase),
  `hx 1|0` streams `LOAD t_us= raw= pos_mm=` lines from `loop()`, `hx_offset`/`hx_scale` stored in NVS for the
  CLI. `cli/friction.py`: `shake.py weight [--tare] [--cal G]` (menu `w`), `shake.py friction V D [--mass-g M]`
  (menu `f`) = `jog` at V with the load logged to `runs/*_friction_*`. Host test and a fake ESP32 only, not
  on hardware yet. Also fixed: `shake.py` run as `__main__` left lazily imported modules with a second
  `TableError` that `main()` missed.
- 20 Nov 2026: firmware 0.3.1 = `main.cpp` split into classes, no behaviour change (host test output
  identical apart from the version). `board_config.h` (pins, mechanics), `Settings`, `Motor`,
  `TrajectorySource` (profile/sine), `Playback` (raw queue task), `AccelLogger`, `LoadCellStream`,
  `CommandHandler`; `main.cpp` only wires them up. Only protocol change: a bad speed on `start` now
  replies `ERR usage: start [speed_mm_s]`. Host test now builds `src/*.cpp` (see README). Not yet
  compiled with PlatformIO (pio not installed on this Mac).
- First hardware checks to watch: `EVT run_end` counters (`underruns`, `overruns`, `dropped` = 0), ADXL
  axis/orientation (`adxl`), stalls at the full-speed sine (`sine 1.5 70 5`).
