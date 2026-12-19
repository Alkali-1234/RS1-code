#!/usr/bin/env python3
"""HX711 load cell: weight reading and the constant-velocity friction test.

Run from shake.py:
    python shake.py weight              live reading until Ctrl+C
    python shake.py weight --tare       zero it first (nothing on the cell)
    python shake.py weight --cal 500    calibrate with a known 500 g mass, then read
    python shake.py friction V D        drag at V mm/s over D mm (+ = right), log the load
    python shake.py friction V D --mass-g M    also print mu_k for a normal load of M grams

The friction test logs at rest, through the move and at rest again, so the CSV
also holds the static break-away peak. Ctrl+C once = decelerated stop, twice =
abort (motor off). The table stays at the end of the drag.

Output in ../runs/: <stamp>_friction_<V>mms_<D>mm.csv with columns
    t_s, raw, load_g, pos_mm
t_s counts from the stream start, pos_mm is the rail position from the step
counter. A .json next to it holds the parameters and the results.
"""

import datetime as dt
import json
import pathlib
import time

import numpy as np

from shake import TableError, confirm, parse_kv

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
G = 9.80665
MIN_SPEED, MAX_SPEED = 0.5, 150.0  # mm/s: the firmware clamps 'jog' to this range
RAW_LIMIT = 2**23 - 1              # the HX711 output sticks here when overloaded
SILENT_S = 1.0                     # no conversion for this long = module not answering
AVERAGE_S = 2.0                    # tare and calibration readings
READ_EVERY_S = 0.5                 # one printed line of the live reading
PRE_S, POST_S = 1.5, 1.5           # logged at rest before and after the drag
SETTLE_CONVERSIONS = 4             # HX711 output settling after a force change
MIN_SAMPLES = 5                    # fewer constant-speed samples than this: warn


class LoadStream:
    """`with LoadStream(t) as s:` keeps the firmware's LOAD lines coming.
    s.rows collects (t_s, raw, pos_mm)."""

    def __init__(self, table):
        self.t = table
        self.rows = []
        self._last = 0.0

    def __enter__(self):
        self.t.drain()
        self.t.cmd("hx 1")
        self._last = time.monotonic()
        return self

    def __exit__(self, *exc):
        self.t.cmd("hx 0")

    def read(self, timeout=0.05):
        """Take one line. Returns it, or None for a LOAD line or a timeout."""
        line = self.t._readline(timeout)
        now = time.monotonic()
        if line and line.startswith("LOAD"):
            try:
                kv = parse_kv(line)
                row = int(kv["t_us"]) * 1e-6, int(kv["raw"]), float(kv["pos_mm"])
            except (KeyError, ValueError):
                return None  # a garbled line costs one sample, not the run
            self.rows.append(row)
            self.t.view.point(row[2])
            self._last = now
            return None
        if now - self._last > SILENT_S:
            raise TableError(f"no data from the HX711 for {SILENT_S:g} s. Check VCC = 3V3, GND, "
                             "DT = GPIO32, SCK = GPIO33")
        return line

    def collect(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            line = self.read()
            if line and line.startswith("EVT"):
                self.t._note_event(line)


def saturated(raw):
    return np.abs(raw).max() >= RAW_LIMIT


def average_raw(t):
    with LoadStream(t) as s:
        s.collect(AVERAGE_S)
    raw = np.array([r[1] for r in s.rows], float)
    if saturated(raw):
        raise TableError("the HX711 is at full scale: check the load cell wiring (E+ E- A+ A-)")
    return float(raw.mean())


def tare(t):
    input("   Take everything off the load cell, then press Enter... ")
    offset = average_raw(t)
    t.cmd(f"set hx_offset {offset:.1f}")
    print(f"   Zero saved on the ESP32: hx_offset = {offset:.1f}")


def calibrate(t, grams):
    input("   Take everything off the load cell, then press Enter... ")
    offset = average_raw(t)
    input(f"   Put the {grams:g} g mass on the load cell, then press Enter... ")
    scale = (average_raw(t) - offset) / grams
    if abs(scale) < 1.0:
        raise TableError(f"the reading barely changed ({scale:.3f} counts/g): is the mass on the "
                         "cell, and are A+ and A- connected?")
    t.cmd(f"set hx_offset {offset:.1f}")
    t.cmd(f"set hx_scale {scale:.3f}")
    print(f"   Saved on the ESP32: hx_offset = {offset:.1f}, hx_scale = {scale:.3f} counts/g")


def live_reading(t):
    cfg = t.config()
    offset, scale = cfg.get("hx_offset", 0.0), cfg.get("hx_scale", 0.0)
    if not scale:
        print("   Not calibrated yet, so only raw counts:  python shake.py weight --cal GRAMS")
    print("   Reading the load cell. Ctrl+C to stop.")
    with LoadStream(t) as s:
        try:
            while True:
                n0 = len(s.rows)
                s.collect(READ_EVERY_S)
                rows = np.array(s.rows[n0:], float)
                if len(rows) < 2:
                    continue
                raw = rows[:, 1]
                sps = (len(rows) - 1) / (rows[-1, 0] - rows[0, 0])
                text = f"raw {raw.mean():11.0f} ±{raw.std():<5.0f} {sps:3.0f} SPS"
                if scale:
                    grams = (raw.mean() - offset) / scale
                    text = f"{grams:9.1f} g  {grams * G / 1000:7.3f} N   {text}"
                print(f"   {text}{'   FULL SCALE' if saturated(raw) else ''}", flush=True)
        except KeyboardInterrupt:
            print()


def weight(t, do_tare=False, cal=None):
    if cal is not None:
        calibrate(t, cal)
    elif do_tare:
        tare(t)
    live_reading(t)


def weight_menu(t):
    line = input("   Enter = read, t = tare first, or a known mass in g to calibrate: ").strip().lower()
    if line == "t":
        weight(t, do_tare=True)
    else:
        weight(t, cal=float(line) if line else None)


def wait_drag_end(t, s, timeout):
    """Log until the drag ends. Returns 'done', 'stop' or 'abort'."""
    deadline = time.monotonic() + timeout
    result = "done"
    stops = 0
    while True:
        try:
            line = s.read()
            if line and line.startswith("EVT"):
                t._note_event(line)
                if line.startswith("EVT done"):
                    return result
                if line.startswith("EVT abort"):
                    return "abort"
            if time.monotonic() > deadline:
                t.ser.write(b"abort\n")
                t.view.end("error")
                raise TableError("the move did not finish in time; sent abort")
        except KeyboardInterrupt:
            stops += 1
            result = "stop"
            t.ser.write(b"stop\n" if stops == 1 else b"abort\n")
            print("\n   Ctrl+C: " + ("stopping (again = abort)" if stops == 1 else "ABORT, motor off"))


def summarize(rows, pos0, dist, ramp_mm, offset, scale, mass_g):
    """Load in the constant-speed part of a finished drag."""
    t_s, raw, pos = np.array(rows, float).T
    load = (raw - offset) / scale
    travel = np.abs(pos - pos0)
    moved = np.flatnonzero(travel > 0)
    const = np.flatnonzero((travel >= ramp_mm) & (travel <= abs(dist) - ramp_mm))
    good = const[SETTLE_CONVERSIONS:]
    res = dict(sps=round((len(t_s) - 1) / (t_s[-1] - t_s[0]), 2), samples=int(good.size))
    if moved.size:
        res["rest_g"] = round(float(load[:moved[0]].mean()), 2)
        res["peak_g"] = round(float(load[moved[0]:][np.argmax(np.abs(load[moved[0]:]))]), 2)
    if good.size:
        mean = float(load[good].mean())
        res.update(load_g=round(mean, 2), std_g=round(float(load[good].std()), 2),
                   force_n=round(mean * G / 1000, 4))
        if mass_g:
            res["mu_k"] = round(abs(mean) / mass_g, 4)
    return res


def print_summary(res):
    print(f"   {res['sps']:.0f} SPS, {res['samples']} samples at constant speed after settling")
    if "load_g" in res:
        print(f"   load {res['load_g']:.1f} ± {res['std_g']:.1f} g = {res['force_n']:.3f} N")
    print(f"   at rest before: {res.get('rest_g', 0):.1f} g, largest in the move: {res.get('peak_g', 0):.1f} g")
    if "mu_k" in res:
        print(f"   mu_k = {res['mu_k']:.3f}")
    if res["samples"] < MIN_SAMPLES:
        print(f"   !! fewer than {MIN_SAMPLES} samples: drag slower or further, or set the HX711 to 80 SPS "
              "(RATE pin high)")


def friction_test(t, speed, dist, mass_g=None, yes=False):
    st = t.status()
    if not st["referenced"]:
        raise TableError("not referenced: run  python shake.py setup  first")
    cfg = t.config()
    offset, scale = cfg.get("hx_offset", 0.0), cfg.get("hx_scale", 0.0)
    if not scale:
        raise TableError("load cell not calibrated: run  python shake.py weight --cal GRAMS  first")
    if not MIN_SPEED <= speed <= MAX_SPEED:
        raise TableError(f"speed must be {MIN_SPEED:g} ... {MAX_SPEED:g} mm/s")
    pos0, target = st["pos_mm"], st["pos_mm"] + dist
    if not cfg["min_mm"] <= target <= cfg["max_mm"]:
        raise TableError(f"the drag ends at {target:.1f} mm, outside the soft limits "
                         f"[{cfg['min_mm']:g}, {cfg['max_mm']:g}]. Jog the table first.")
    ramp_mm = speed**2 / (2 * cfg["accel"])
    if 2 * ramp_mm >= abs(dist):
        raise TableError(f"{speed:g} mm/s needs more than {2 * ramp_mm:.1f} mm to reach constant speed")
    const_s = (abs(dist) - 2 * ramp_mm) / speed

    print(f"   Drag from x = {pos0:.1f} to {target:.1f} mm at {speed:g} mm/s: {const_s:.1f} s at constant "
          f"speed ({ramp_mm:.1f} mm ramp at each end, accel {cfg['accel']:g} mm/s²).")
    if not yes:
        print("   No limit switches: keep hands clear; Ctrl+C = stop, Ctrl+C twice = abort, or the E-stop.")
        if not confirm("Table clear, slider tied to the load cell?"):
            return None

    command = f"jog {dist:g} {speed:g}"
    t.view.begin("move", f"Friction test {speed:g} mm/s", cfg)
    with LoadStream(t) as s:
        s.collect(PRE_S)
        try:
            t.cmd(command)
        except TableError:
            t.view.end("error")
            raise
        print("   dragging ...", flush=True)
        end = wait_drag_end(t, s, abs(dist) / speed + 2 * speed / cfg["accel"] + 3.0)
        t.view.end(end)
        try:
            s.collect(POST_S)
        except KeyboardInterrupt:
            print()
    print(f"   end: {end}, x = {s.rows[-1][2]:.2f} mm")

    res = None
    if end == "done":
        res = summarize(s.rows, pos0, dist, ramp_mm, offset, scale, mass_g)
        print_summary(res)
    else:
        print("   Stopped early: the raw log is saved, but the constant-speed average is skipped.")
    if saturated(np.array([r[1] for r in s.rows], float)):
        print("   !! the HX711 hit full scale during this test")
    return save(s.rows, offset, scale, command, end, speed, dist, mass_g, ramp_mm, res)


def friction_menu(t):
    line = input("   speed_mm_s dist_mm [mass_g]  (e.g. 20 150 1200): ").split()
    if len(line) in (2, 3):
        vals = [float(v) for v in line]
        friction_test(t, vals[0], vals[1], vals[2] if len(vals) == 3 else None)


def save(rows, offset, scale, command, end, speed, dist, mass_g, ramp_mm, res):
    RUNS.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = RUNS / f"{stamp}_friction_{speed:g}mms_{dist:g}mm"
    t_s, raw, pos = np.array(rows, float).T
    np.savetxt(f"{base}.csv", np.column_stack([t_s, raw, (raw - offset) / scale, pos]),
               fmt=["%.6f", "%d", "%.2f", "%.3f"], delimiter=",",
               header="t_s,raw,load_g,pos_mm", comments="")
    meta = dict(command=command, end=end, speed_mm_s=speed, dist_mm=dist, mass_g=mass_g,
                ramp_mm=round(ramp_mm, 3), hx_offset=offset, hx_scale=scale, result=res)
    with open(f"{base}.json", "w") as f:
        json.dump(meta, f, indent=2)
    print(f"   wrote {pathlib.Path(f'{base}.csv').relative_to(ROOT)}")
    return f"{base}.csv"
