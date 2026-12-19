#!/usr/bin/env python3
"""Play El Centro (or a sine test) on the table and log the deck accelerometer.

Usage:
    python log_run.py                 full-scale El Centro (asks before moving)
    python log_run.py --pct 25        25 % amplitude
    python log_run.py --sine 2 20 10  sine test: 2 Hz, 20 mm amplitude, 10 cycles
    python log_run.py --yes ...       skip the "hands clear?" question
    python log_run.py --live ...      also show the carriage position live in the browser

The table must be referenced and at the start position first (shake.py setup).
Ctrl+C once = decelerated stop, twice = abort (motor off).

Output in ../runs/: <stamp>_<name>.csv with columns
    t_s, ax_g, ay_g, az_g, seg, pos_mm
t_s is the sample time from the playback start (= profile time), seg the 1 ms
profile segment playing at that moment, pos_mm the executed table position
relative to the start (from the step counter). A .json next to it holds the
run parameters and the firmware's end-of-run counters.
"""

import argparse
import datetime as dt
import json
import pathlib
import struct
import sys
import time

import numpy as np

from shake import LIVE_POLL_S, Table, TableError, confirm, find_port, parse_kv, start_live_view

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
MOTION_CSV = ROOT / "data/motion_1khz.csv"
SYNC = b"\xa5\x5a"
FRAME_ACC = 0x01
G_PER_LSB = 0.0039          # ADXL345 full resolution
USTEPS_PER_MM = 40.0
SINE_REST_S = 1.0           # firmware SINE_REST_MS


class FrameReader:
    """Splits the serial stream into text lines and binary frames."""

    def __init__(self, table):
        self.t = table
        self.buf = table._buf          # whatever Table already read past the OK line
        table._buf = b""
        self.bad = 0

    def poll(self):
        """Yield ('text', str) and ('frame', type, payload) items available now."""
        self.buf += self.t.ser.read(self.t.ser.in_waiting or 1)
        while True:
            if self.buf.startswith(SYNC):
                if len(self.buf) < 5:
                    return
                typ, n = self.buf[2], struct.unpack_from("<H", self.buf, 3)[0]
                if len(self.buf) < 6 + n:
                    return
                payload, ck = self.buf[5:5 + n], self.buf[5 + n]
                x = 0
                for b in payload:
                    x ^= b
                if x != ck:
                    self.bad += 1
                    self.buf = self.buf[1:]        # resync on the next marker
                    continue
                self.buf = self.buf[6 + n:]
                yield ("frame", typ, payload)
                continue
            i_sync, i_nl = self.buf.find(SYNC), self.buf.find(b"\n")
            if i_nl >= 0 and (i_sync < 0 or i_nl < i_sync):
                line, self.buf = self.buf[:i_nl], self.buf[i_nl + 1:]
                yield ("text", line.decode(errors="replace").strip())
            elif i_sync > 0:
                self.bad += 1                      # bytes that are neither: drop
                self.buf = self.buf[i_sync:]
            else:
                return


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


def sample_times(batches, odr_nominal):
    """Times [s] of all samples. Each batch holds the samples in the FIFO at
    read time t_us, so its last sample was taken within one sample period
    before t_us. Within a run of consecutive batches (no lost frames, no FIFO
    overrun) the samples are equally spaced: fit the period, then put the
    sample grid on the lower envelope of the read times."""
    n_tot = sum(b["n"] for b in batches)
    t = np.empty(n_tot)
    # split into runs of uninterrupted batches
    runs, cur = [], []
    for b in batches:
        if cur and (b["seq"] != (cur[-1]["seq"] + 1) & 0xFFFF or b["flags"] & 1):
            runs.append(cur)
            cur = []
        cur.append(b)
    if cur:
        runs.append(cur)
    k0, periods = 0, []
    for r in runs:
        counts = np.cumsum([b["n"] for b in r]) - 1          # index of each batch's last sample
        tr = np.array([b["t_us"] for b in r]) * 1e-6
        keep = np.array([b["n"] for b in r]) > 0
        if keep.sum() >= 10:
            period = np.polyfit(counts[keep], tr[keep], 1)[0]
        else:
            period = 1.0 / odr_nominal
        periods.append(period)
        off = np.min(tr[keep] - period * counts[keep]) if keep.any() else 0.0
        n = int(counts[-1]) + 1
        t[k0:k0 + n] = off + period * np.arange(n)
        k0 += n
    return t, (1.0 / np.median(periods) if periods else odr_nominal), len(runs)


def run_and_log(t, args):
    st = t.status()
    if not st["referenced"]:
        raise TableError("not referenced: run  python shake.py setup  first")
    if not st["adxl"]:
        print("   !! The ESP32 does not see the ADXL345 (check wiring; 'adxl' in the raw terminal).")
        if not confirm("Run WITHOUT accelerometer data?"):
            return None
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
    odr = float(info.get("adxl_hz", 1600))
    print(f"   running ({n_ms / 1000:.1f} s) ...")
    if t.view.active:
        t.view.begin("sine" if args.sine else "run", label, cfg, n_ms / 1000, commanded(args, n_ms))
    # The accelerometer frames carry the position; without them, poll it.
    poll = t.view.active and info.get("adxl") != "1"
    x_start, next_poll = cfg["start_mm"], 0.0

    rd = FrameReader(t)
    batches, end_line, stops = [], None, 0
    deadline = time.monotonic() + n_ms / 1000 + 15
    last_print = 0.0
    while end_line is None:
        try:
            if poll and time.monotonic() >= next_poll:
                next_poll = time.monotonic() + LIVE_POLL_S
                t.poll_position()
            for item in rd.poll():
                if item[0] == "text":
                    line = item[1]
                    if t.take_position(line, time.monotonic() - t_go):
                        continue
                    if line.startswith("EVT run_end"):
                        end_line = line
                    elif line.startswith("EVT abort"):
                        print(f"   !! {line}")
                    elif line:
                        print(f"   {line}")
                elif item[1] == FRAME_ACC:
                    p = item[2]
                    t_us, pos, seq, n, flags = struct.unpack_from("<IiHBB", p, 0)
                    xyz = np.frombuffer(p, "<i2", count=3 * n, offset=12).reshape(n, 3)
                    batches.append(dict(t_us=t_us, pos=pos, seq=seq, n=n, flags=flags, xyz=xyz))
                    t.view.point(x_start + pos / USTEPS_PER_MM, t_us * 1e-6)
                    if t_us * 1e-6 - last_print >= 5:
                        last_print = t_us * 1e-6
                        print(f"   t = {last_print:5.1f} s   x = {pos / USTEPS_PER_MM:+7.1f} mm", flush=True)
            if time.monotonic() > deadline:
                t.ser.write(b"abort\n")
                t.view.end("error")
                raise TableError("no end-of-run message from the ESP32; sent abort")
        except KeyboardInterrupt:
            stops += 1
            t.ser.write(b"stop\n" if stops == 1 else b"abort\n")
            print("\n   Ctrl+C: " + ("stopping (again = abort)" if stops == 1 else "ABORT, motor off"))
    kv = parse_kv(end_line)
    t._buf = rd.buf  # nothing binary follows run_end: hand the rest back
    t.finish_polls()
    t.view.point(float(kv["pos_mm"]))
    t.view.end(kv.get("reason"))
    print(f"   end: {end_line[4:]}")
    if rd.bad:
        print(f"   !! {rd.bad} corrupted frame(s) skipped")
    return save(name, command, reply, kv, batches, odr, rd.bad)


def save(name, command, reply, end_kv, batches, odr_nominal, bad_frames):
    RUNS.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = RUNS / f"{stamp}_{name}"
    meta = dict(command=command, start_reply=reply, end=end_kv, frames=len(batches),
                bad_frames=bad_frames, profile_crc_on_disk=profile_crc_on_disk())
    if batches:
        xyz = np.concatenate([b["xyz"] for b in batches]).astype(float) * G_PER_LSB
        t_s, odr, n_runs = sample_times(batches, odr_nominal)
        tb = np.array([b["t_us"] for b in batches]) * 1e-6
        pb = np.array([b["pos"] for b in batches]) / USTEPS_PER_MM
        pos = np.interp(t_s, tb, pb)
        seg = np.floor(t_s * 1000).astype(int)
        np.savetxt(f"{base}.csv", np.column_stack([t_s, xyz, seg, pos]),
                   fmt=["%.6f", "%.5f", "%.5f", "%.5f", "%d", "%.3f"], delimiter=",",
                   header="t_s,ax_g,ay_g,az_g,seg,pos_mm", comments="")
        lost = sum(1 for a, b in zip(batches, batches[1:]) if b["seq"] != (a["seq"] + 1) & 0xFFFF)
        meta.update(samples=int(xyz.shape[0]), odr_measured_hz=round(odr, 2), gaps=n_runs - 1,
                    lost_frames=lost)
        print(f"   {xyz.shape[0]} samples, measured ODR {odr:.1f} Hz, {n_runs - 1} gap(s)")
        print(f"   wrote {pathlib.Path(f'{base}.csv').relative_to(ROOT)}")
    else:
        print("   no accelerometer data")
    with open(f"{base}.json", "w") as f:
        json.dump(meta, f, indent=2)
    return f"{base}.csv"


def main():
    ap = argparse.ArgumentParser(description="Run El Centro / a sine test and log the ADXL345")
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
