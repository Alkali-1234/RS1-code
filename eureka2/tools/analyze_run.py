#!/usr/bin/env python3
"""Analyse a logged run: measured deck motion vs command, and the FPS prediction.

    python tools/analyze_run.py runs/20261023-140000_elcentro_100pct.csv
    python tools/analyze_run.py RUN.csv --track runs/..._track.csv   # add the camera track

1. Measured deck acceleration (ADXL345 X): bias from the still first second,
   sign fixed so it correlates positively with the command, zero-phase
   low-pass (--lp-hz), resampled to 1 kHz. Compared with the commanded
   acceleration: gain, lag, RMS error, peaks. The measured acceleration is also
   integrated twice (both get a quadratic detrend + 0.3 Hz high-pass) and compared with
   the executed step position, as a check on the accelerometer and the belt.
2. FPS simulator (tools/fps_ref.py, stick-slip, dt = 0.002 s) driven by the
   commanded and by the measured deck acceleration -> slider displacement
   relative to the dish, u_max and a_max.
3. With --track: compare the measured-input prediction with the camera track
   (t_s, x_mm: slider relative to dish, + toward the idler, t in run time,
   as written by tools/track_slider.py).

Writes <run>_analysis.png, <run>_fps.csv (t, predicted slider x and a_abs)
and prints a summary. Plots are black and white.
"""

import argparse
import json
import pathlib
import re
import sys

import numpy as np
from scipy.integrate import cumulative_trapezoid
from scipy.signal import butter, sosfiltfilt

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fps_ref  # noqa: E402

G = 9.80665
ROOT = pathlib.Path(__file__).resolve().parent.parent
MOTION_CSV = ROOT / "data/motion_1khz.csv"
FS = 1000.0
SINE_REST_S = 1.0  # firmware SINE_REST_MS


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x**3 * (10 - 15 * x + 6 * x**2)


def commanded(command):
    """(t, pos_mm, acc_g) at 1 kHz for the firmware command that was run."""
    m = re.match(r"run ([\d.]+)", command)
    if m:
        d = np.loadtxt(MOTION_CSV, delimiter=",", comments="#")
        s = float(m.group(1)) / 100
        return d[:, 0], d[:, 1] * s, d[:, 4] * s, f"El Centro NS 0.6 g x {s:g}"
    m = re.match(r"sine ([\d.]+) ([\d.]+) ([\d.]+)", command)
    if m:
        f, amp, cyc = map(float, m.groups())
        dur, ramp = cyc / f, min(2 / f, cyc / f / 2)
        t = np.arange(int(round((2 * SINE_REST_S + dur) * FS)) + 1) / FS
        tt = t - SINE_REST_S
        env = smoothstep(tt / ramp) * smoothstep((dur - tt) / ramp) * ((tt > 0) & (tt < dur))
        x = amp * env * np.sin(2 * np.pi * f * tt)
        acc = np.gradient(np.gradient(x, 1 / FS), 1 / FS) / 1000 / G
        return t, x, acc, f"sine {f:g} Hz +/-{amp:g} mm"
    raise SystemExit(f"don't know the command {command!r}")


def lag_xcorr(a, b, max_lag):
    """Lag (samples) that best aligns b to a: b[n + lag] ~ a[n]."""
    lags = np.arange(-max_lag, max_lag + 1)
    n = len(a)
    c = [np.dot(a[max(0, -k):n - max(0, k)], b[max(0, k):n - max(0, -k)]) for k in lags]
    return int(lags[int(np.argmax(c))])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("run", type=pathlib.Path, help="CSV written by cli/log_run.py")
    ap.add_argument("--track", type=pathlib.Path, help="camera track CSV (t_s, x_mm)")
    ap.add_argument("--lp-hz", type=float, default=25.0, help="low-pass for the measured accel")
    ap.add_argument("--axis", default="ax", choices=["ax", "ay", "az"], help="accelerometer axis along the rail")
    ap.add_argument("--R", type=float, default=0.9941, help="dish radius [m]")
    ap.add_argument("--mu-s", type=float, default=0.12)
    ap.add_argument("--mu-k", type=float, default=0.10)
    ap.add_argument("--dt", type=float, default=0.002, help="simulator step [s] (keep <= 0.002)")
    args = ap.parse_args()

    meta = json.loads(args.run.with_suffix(".json").read_text())
    tc, xc, ac, label = commanded(meta["command"])
    run = np.genfromtxt(args.run, delimiter=",", names=True)
    ts, raw = run["t_s"], run[f"{args.axis}_g"]
    fs_adxl = 1 / np.median(np.diff(ts))

    # ---- measured deck acceleration on the 1 kHz command grid ---------------
    still = ts < min(1.0, ts[-1] / 4)
    bias = raw[still].mean()
    sos = butter(4, args.lp_hz, btype="low", fs=fs_adxl, output="sos")
    a_lp = sosfiltfilt(sos, raw - bias)
    n = min(len(tc), int(ts[-1] * FS))
    t = tc[:n]
    am = np.interp(t, ts, a_lp)
    acmd_lp = sosfiltfilt(butter(4, args.lp_hz, btype="low", fs=FS, output="sos"), ac[:n])
    sign = 1.0 if np.dot(am, acmd_lp) >= 0 else -1.0
    am *= sign
    lag = lag_xcorr(acmd_lp, am, int(0.1 * FS))
    gain = np.dot(am, acmd_lp) / np.dot(acmd_lp, acmd_lp)
    am_al = np.roll(am, -lag)
    rms_err = np.sqrt(np.mean((am_al - acmd_lp) ** 2))
    rms_cmd = np.sqrt(np.mean(acmd_lp**2))

    # ---- displacement: integrated accel vs executed steps -------------------
    pos_exec = np.interp(t, ts, run["pos_mm"])
    hp = butter(4, 0.3, btype="high", fs=FS, output="sos")

    def lowcut(y):  # identical treatment for both: quadratic detrend, then HP 0.3 Hz
        return sosfiltfilt(hp, y - np.polyval(np.polyfit(t, y, 2), t))

    v = cumulative_trapezoid(am * G, dx=1 / FS, initial=0)
    u = lowcut(cumulative_trapezoid(v, dx=1 / FS, initial=0) * 1000)
    pos_hp = lowcut(pos_exec)
    track_err = np.max(np.abs(pos_exec - xc[:n]))

    # ---- FPS predictions --------------------------------------------------------
    fp, fpp = fps_ref.sphere(args.R)
    T = t[-1]
    sim = {}
    for key, a_in in (("command", ac[:n]), ("measured", am)):
        out = fps_ref.simulate(fp, fpp, t, a_in, dt=args.dt, T=T, mu_s=args.mu_s, mu_k=args.mu_k)
        me = fps_ref.metrics(out)
        sim[key] = dict(t=out["t"], x=out["x"][:, 0] * 1000, a=out["a_abs"][:, 0] / G,
                        u_max=me["u_max"][0] * 1000, a_max=me["a_max_g"][0], n_cut=out["n_cut"])

    print(f"run      {args.run.name}: {label}, {ts.size} samples at {fs_adxl:.0f} Hz, {T:.1f} s")
    print(f"         firmware end: {meta.get('end', {})}")
    print(f"deck     axis {args.axis}{' (sign flipped: X points toward the motor)' if sign < 0 else ''}, "
          f"bias {bias:+.4f} g, low-pass {args.lp_hz:g} Hz")
    print(f"  peak   command {np.abs(ac[:n]).max():.3f} g, measured {np.abs(am).max():.3f} g "
          f"(both low-passed: {np.abs(acmd_lp).max():.3f} / {np.abs(am).max():.3f} g)")
    print(f"  fit    gain {gain:.3f}, lag {lag:+d} ms, RMS error {rms_err:.4f} g = "
          f"{100 * rms_err / rms_cmd:.1f} % of the command RMS")
    print(f"  steps  executed position vs command: max |diff| {track_err:.3f} mm "
          f"(should be ~0: the firmware executes the profile exactly)")
    print(f"  double integral of the measured accel vs executed (same detrend + HP 0.3 Hz): "
          f"RMS {np.sqrt(np.mean((u - pos_hp) ** 2)):.1f} mm, peaks {np.abs(u).max():.0f} / "
          f"{np.abs(pos_hp).max():.0f} mm")
    for key, s in sim.items():
        print(f"FPS ({key:<8}) u_max {s['u_max']:.1f} mm, a_max {s['a_max']:.3f} g "
              f"(R = {args.R:g} m, mu_s {args.mu_s:g}, mu_k {args.mu_k:g})")

    trk = None
    if args.track:
        d = np.genfromtxt(args.track, delimiter=",", names=True)
        trk = (d["t_s"], d["x_mm"])
        pred = np.interp(trk[0], sim["measured"]["t"], sim["measured"]["x"])
        ok = (trk[0] >= 0) & (trk[0] <= T) & np.isfinite(trk[1])
        e = trk[1][ok] - pred[ok]
        print(f"camera   {args.track.name}: {ok.sum()} frames; tracked u_max {np.abs(trk[1][ok]).max():.1f} mm, "
              f"predicted {np.abs(pred[ok]).max():.1f} mm; RMS error {np.sqrt(np.mean(e**2)):.1f} mm, "
              f"max {np.abs(e).max():.1f} mm")

    base = args.run.with_suffix("")
    np.savetxt(f"{base}_fps.csv",
               np.column_stack([sim["measured"]["t"], sim["command"]["x"], sim["measured"]["x"],
                                sim["command"]["a"], sim["measured"]["a"]]),
               fmt="%.5f", delimiter=",", comments="",
               header="t_s,x_cmd_mm,x_meas_mm,a_abs_cmd_g,a_abs_meas_g")
    plot(f"{base}_analysis.png", t, ac[:n], acmd_lp, am_al, xc[:n], pos_exec, u, pos_hp, sim, trk, label, args)
    print(f"wrote    {pathlib.Path(f'{base}_analysis.png').name}, {pathlib.Path(f'{base}_fps.csv').name}")


def plot(path, t, ac, acmd_lp, am, xc, pos_exec, u, pos_hp, sim, trk, label, args):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(4, 1, figsize=(10, 11), sharex=True)
    ax[0].plot(t, acmd_lp, color="0.6", lw=1.2, label=f"command (LP {args.lp_hz:g} Hz)")
    ax[0].plot(t, am, color="k", lw=0.6, label="measured deck (lag-aligned)")
    ax[0].set_ylabel("deck accel [g]")
    ax[1].plot(t, xc, color="0.6", lw=2.0, label="command")
    ax[1].plot(t, pos_exec, color="k", lw=0.8, ls="--", label="executed (steps)")
    ax[1].set_ylabel("deck position [mm]")
    ax[2].plot(t, pos_hp, color="0.6", lw=1.5, label="executed, detrend + HP 0.3 Hz")
    ax[2].plot(t, u, color="k", lw=0.7, label="double integral of measured accel")
    ax[2].set_ylabel("deck disp. [mm]")
    s_c, s_m = sim["command"], sim["measured"]
    ax[3].plot(s_c["t"], s_c["x"], color="0.6", lw=1.5, label=f"FPS, command input (u_max {s_c['u_max']:.1f})")
    ax[3].plot(s_m["t"], s_m["x"], color="k", lw=0.9, label=f"FPS, measured input (u_max {s_m['u_max']:.1f})")
    if trk is not None:
        ax[3].plot(trk[0], trk[1], color="k", lw=0, marker=".", ms=2, label="camera track")
    ax[3].set_ylabel("slider rel. dish [mm]")
    ax[3].set_xlabel("time from playback start [s]")
    for a_ in ax:
        a_.legend(loc="upper right", fontsize=8)
        a_.grid(color="0.85", lw=0.5)
    fig.suptitle(label)
    fig.tight_layout()
    fig.savefig(path, dpi=130)


if __name__ == "__main__":
    main()
