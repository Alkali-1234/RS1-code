"""Live view without the ESP32: play the commanded motion, or a logged run, in real time.

    python shake.py view                        El Centro at 100 % (commanded motion, preview)
    python shake.py view --pct 50
    python shake.py view --sine 1.5 70 5        sine: F_HZ AMP_MM [CYCLES]
    python shake.py view runs/<run>.csv         a logged run (executed position from the step counter)
    python shake.py view ... --loop             repeat until Ctrl+C (e.g. a display at the stand)

The page labels these as "Preview" / "Replay", so they can't be taken for the table moving.
Without an ESP32 the rail config is the firmware default (start 393 mm, soft limits 105-560 mm);
--start-mm changes the start position.
"""

import argparse
import json
import pathlib
import re
import time
import webbrowser

import numpy as np

from live_view import LiveView
from log_run import MOTION_CSV, commanded, profile_crc_on_disk

RAIL = dict(start_mm=393.0, min_mm=105.0, max_mm=560.0, ref_mm=110.0)  # firmware DEFAULTS
VIEW_HZ = 250        # points per second sent to the page (the run log has 1600)
PUSH_S = 0.02
PAUSE_S = 3.0        # between repeats with --loop


def from_command(command, crc=None):
    """'run 50' / 'sine 1.5 70 5' -> (label, args for commanded(), n_ms). crc: profile CRC of a
    logged run; the commanded El Centro is only returned if it matches data/motion_1khz.csv."""
    m = re.match(r"sine ([\d.]+) ([\d.]+) ([\d.]+)", command)
    if m:
        f, amp, cyc = map(float, m.groups())
        args = argparse.Namespace(sine=[f, amp, cyc], pct=None)
        return f"Sine test {f:g} Hz, ±{amp:g} mm", args, 2000 + round(cyc / f * 1000)
    m = re.match(r"run ([\d.]+)", command)
    if m:
        pct = float(m.group(1))
        args = None if crc and crc != profile_crc_on_disk() else argparse.Namespace(sine=None, pct=pct)
        return f"El Centro 1940 NS, {pct:g} % of 0.6 g", args, None
    raise SystemExit(f"don't know the command {command!r}")


def source(a):
    """(kind, label, trace legend, t_s, x_mm from start, duration, commanded or None)."""
    if a.run_csv:
        path = pathlib.Path(a.run_csv)
        d = np.loadtxt(path, delimiter=",", skiprows=1)        # t_s,ax_g,ay_g,az_g,seg,pos_mm
        t, x = d[:, 0], d[:, 5]
        step = max(1, int(round(t.size / max(t[-1] - t[0], 1e-3) / VIEW_HZ)))
        t, x = t[::step], x[::step]
        cmd, label = None, path.stem
        meta_path = path.with_suffix(".json")
        if meta_path.exists():
            meta = json.loads(meta_path.read_text())
            label, args, n_ms = from_command(meta["command"], meta.get("profile_crc_on_disk"))
            if args is not None:
                cmd = commanded(args, n_ms or int(round(t[-1] * 1000)))
            else:
                print("   (the run used another profile than data/motion_1khz.csv: no commanded overlay)")
        return ("replay", f"Replay: {label} ({path.stem[:15]})", "recorded (step counter)",
                t, x, float(t[-1]), cmd)
    if a.sine:
        if len(a.sine) not in (2, 3):
            raise SystemExit("--sine takes F_HZ AMP_MM [CYCLES]")
        cyc = a.sine[2] if len(a.sine) > 2 else 10
        label, args, n_ms = from_command(f"sine {a.sine[0]:g} {a.sine[1]:g} {cyc:g}")
    else:
        if not MOTION_CSV.exists():
            raise SystemExit(f"{MOTION_CSV} is missing: run tools/prep_motion.py")
        label, args, n_ms = from_command(f"run {a.pct:g}")
    t, x = commanded(args, n_ms)  # n_ms only matters for the sine
    return "preview", f"Preview: {label}", "commanded (preview, no table)", t, x, float(t[-1]), (t, x)


def play(view, src, rail):
    kind, label, trace, t, x, duration, cmd = src
    view.begin(kind, label, rail, duration, cmd, trace=trace)
    t0, i = time.monotonic(), 0
    while i < t.size:
        j = int(np.searchsorted(t, time.monotonic() - t0, side="right"))
        for k in range(i, j):
            view.point(rail["start_mm"] + x[k], float(t[k]))
        i = j
        time.sleep(PUSH_S)
    view.end("done")


def main(a):
    src = source(a)
    rail = dict(RAIL, start_mm=a.start_mm)
    view = LiveView(a.http_port)
    view.set_rail(rail)
    view.point(rail["start_mm"])
    print(f"Live view (no ESP32): {view.url}   {src[1]}, {src[5]:.1f} s")
    webbrowser.open(view.url)
    if not view.wait_for_viewer(15.0):
        print("   no browser connected yet; playing anyway")
    time.sleep(1.0)
    try:
        while True:
            if not a.run_csv:  # the Filter panel may have written a new profile
                src = source(a)
            print("   playing ...")
            play(view, src, rail)
            if a.loop:
                time.sleep(PAUSE_S)
                continue
            if input("   done. Enter = play again, q = quit: ").strip().lower() == "q":
                return
    except (KeyboardInterrupt, EOFError):
        view.end("stop")
        print()
