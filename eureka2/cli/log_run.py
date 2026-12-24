#!/usr/bin/env python3
"""Play El Centro (or a sine test) on the table and record what was run.

Usage:
    python log_run.py                 full-scale El Centro (asks before moving)
    python log_run.py --pct 25        25 % amplitude
    python log_run.py --sine 2 20 10  sine test: 2 Hz, 20 mm amplitude, 10 cycles
    python log_run.py --yes ...       skip the "hands clear?" question
    python log_run.py --live ...      also show the carriage position live in the browser

The table must be referenced and at the start position first (shake.py setup).
Ctrl+C once = decelerated stop, twice = abort (motor off).

Output in ../runs/: <stamp>_<name>.json with the command, the firmware's replies
(including the end-of-run counters) and the CRC of the motion profile.
"""

import argparse
import datetime as dt
import json
import pathlib
import sys
import time

import numpy as np

from shake import LIVE_POLL_S, Table, TableError, confirm, find_port, parse_kv, start_live_view

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
MOTION_CSV = ROOT / "data/motion_1khz.csv"
SINE_REST_S = 1.0           # firmware SINE_REST_MS


def profile_crc_on_disk():
    try:
        with open(MOTION_CSV) as f:
            head = f.readline()
        return head.split("crc32=0x")[1].split()[0].lower()
    except (OSError, IndexError):
        return None


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x**3 * (10 - 15 * x + 6 * x**2)


def commanded(args, n_ms):
    """Commanded displacement from the start, (t_s, mm) at 100 Hz, for the live view.
    Same motion as the firmware's sine source / the flashed profile."""
    if args.sine:
        f, amp = args.sine[0], args.sine[1]
        cyc = args.sine[2] if len(args.sine) > 2 else 10
        t = np.arange(0, n_ms / 1000 + 1e-9, 0.01)
        dur, ramp = cyc / f, min(2 / f, cyc / f / 2)
        tt = t - SINE_REST_S
        env = smoothstep(tt / ramp) * smoothstep((dur - tt) / ramp) * ((tt > 0) & (tt < dur))
        return t, amp * env * np.sin(2 * np.pi * f * tt)
    d = np.loadtxt(MOTION_CSV, delimiter=",", comments="#")[::10]
    return d[:, 0], d[:, 1] * args.pct / 100


def run_and_log(t, args):
    st = t.status()
    if not st["referenced"]:
        raise TableError("not referenced: run  python shake.py setup  first")
    cfg = t.config()
    if abs(st["pos_mm"] - cfg["start_mm"]) > 0.05:
        print(f"   Table is at {st['pos_mm']:.2f} mm, the start position is {cfg['start_mm']:g} mm.")
        if not confirm("Move to the start position now?"):
            return None
        t.move_to(cfg["start_mm"])

    if args.sine:
        f, amp = args.sine[0], args.sine[1]
        cyc = args.sine[2] if len(args.sine) > 2 else 10
        command, name = f"sine {f:g} {amp:g} {cyc:g}", f"sine_{f:g}Hz_{amp:g}mm"
        label = f"Sine test {f:g} Hz, ±{amp:g} mm"
        print(f"   Sine test: {f:g} Hz, +/-{amp:g} mm, {cyc:g} cycles "
              f"(peak {2 * np.pi * f * amp:.0f} mm/s, {(2 * np.pi * f) ** 2 * amp / 9806.65:.2f} g)")
    else:
        prof = parse_kv(t.cmd("profile"))
        disk = profile_crc_on_disk()
        print(f"   Profile on the ESP32: {prof['name']}, {int(prof['n_ms']) / 1000:.1f} s, "
              f"{float(prof['min_mm']) * args.pct / 100:+.1f} / {float(prof['max_mm']) * args.pct / 100:+.1f} mm"
              f" at {args.pct:g} %")
        if disk and disk != prof["crc"].lower():
            print(f"   !! crc {prof['crc']} differs from data/motion_1khz.csv ({disk}): "
                  "re-flash the firmware after prep_motion.py, or the analysis will compare the wrong motion.")
            if not confirm("Run anyway?"):
                return None
        command, name = f"run {args.pct:g}", f"elcentro_{args.pct:g}pct"
        label = f"El Centro 1940 NS, {args.pct:g} % of 0.6 g"

    if not args.yes:
        print("   No limit switches: keep hands clear; Ctrl+C = stop, Ctrl+C twice = abort, or the E-stop.")
        if not confirm("Table clear, camera recording?"):
            return None

    t.drain()
    reply = t.cmd(command, timeout=2.0)
    t_go = time.monotonic()
    info = parse_kv(reply)
    n_ms = int(info["n_ms"])
    print(f"   running ({n_ms / 1000:.1f} s) ...")
    if t.view.active:
        t.view.begin("sine" if args.sine else "run", label, cfg, n_ms / 1000, commanded(args, n_ms))
    # The live view gets the position by polling.
    next_poll = 0.0

    end_line, stops = None, 0
    deadline = time.monotonic() + n_ms / 1000 + 15
    while end_line is None:
        try:
            if t.view.active and time.monotonic() >= next_poll:
                next_poll = time.monotonic() + LIVE_POLL_S
                t.poll_position()
            line = t._readline(LIVE_POLL_S)
            if line and not t.take_position(line, time.monotonic() - t_go):
                if line.startswith("EVT run_end"):
                    end_line = line
                elif line.startswith("EVT abort"):
                    print(f"   !! {line}")
                else:
                    print(f"   {line}")
            if time.monotonic() > deadline:
                t.ser.write(b"abort\n")
                t.view.end("error")
                raise TableError("no end-of-run message from the ESP32; sent abort")
        except KeyboardInterrupt:
            stops += 1
            t.ser.write(b"stop\n" if stops == 1 else b"abort\n")
            print("\n   Ctrl+C: " + ("stopping (again = abort)" if stops == 1 else "ABORT, motor off"))
    kv = parse_kv(end_line)
    t.finish_polls()
    t.view.point(float(kv["pos_mm"]))
    t.view.end(kv.get("reason"))
    print(f"   end: {end_line[4:]}")
    return save(name, command, reply, kv)


def save(name, command, reply, end_kv):
    RUNS.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = RUNS / f"{stamp}_{name}.json"
    meta = dict(command=command, start_reply=reply, end=end_kv,
                profile_crc_on_disk=profile_crc_on_disk())
    with open(path, "w") as f:
        json.dump(meta, f, indent=2)
    print(f"   wrote {path.relative_to(ROOT)}")
    return str(path)


def main():
    ap = argparse.ArgumentParser(description="Run El Centro / a sine test and record it")
    ap.add_argument("--port")
    ap.add_argument("--pct", type=float, default=100.0, help="El Centro amplitude in percent")
    ap.add_argument("--sine", type=float, nargs="+", metavar=("F_HZ", "AMP_MM"),
                    help="sine test instead: F_HZ AMP_MM [CYCLES]")
    ap.add_argument("--yes", action="store_true", help="don't ask before moving")
    ap.add_argument("--live", action="store_true", help="show the carriage position live in the browser")
    ap.add_argument("--http-port", type=int, default=8765, help="port of the live view (default 8765)")
    args = ap.parse_args()
    if args.sine and len(args.sine) not in (2, 3):
        ap.error("--sine takes F_HZ AMP_MM [CYCLES]")

    port = find_port(args.port)
    t = Table(port)
    try:
        print(f"Connected to {port}: {t.connect()[3:]}")
        t.drain(0.1)
        if args.live:
            start_live_view(t, args.http_port)
        run_and_log(t, args)
    except TableError as e:
        sys.exit(f"Error: {e}")
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        t.close()


if __name__ == "__main__":
    main()
