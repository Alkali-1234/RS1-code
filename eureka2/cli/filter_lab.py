"""High-pass filter explorer for the live web view (the "Filter" panel of live.html).

For a chosen high-pass cutoff and order it runs the same chain as
tools/prep_motion.py and compares the table motion with the "original"
displacement (same chain without the high-pass). "Apply" writes the profile
files exactly like running prep_motion.py --hp-hz F --hp-order N; the ESP32
only plays the new profile after the firmware is flashed again.

The cutoff only removes slow sway: the shaking above 1 Hz is the same for
every cutoff, which the 'tremor' number shows.
"""

import functools
import pathlib
import re
import sys

import numpy as np
from scipy.signal import butter, sosfiltfilt

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import fps_ref  # noqa: E402
import prep_motion as pm  # noqa: E402

G = 9.80665
DEFAULTS = pm.parser().parse_args([])
R_DISH, MU_S, MU_K = 0.9941, 0.12, 0.10   # FPS prototype (CLAUDE.md)
U_CAP_MM, RIM_MM = 90.0, 100.0            # design displacement, + 10 mm margin to the rim
SPLIT_HZ = 1.0                            # sway below, tremor above
HP_RANGE, ORDERS = (0.02, 2.0), (2, 4, 6, 8)


def check(hp, order):
    """Validate the query values; hp = 0 means no high-pass."""
    if hp != 0 and not HP_RANGE[0] <= hp <= HP_RANGE[1]:
        raise ValueError(f"cutoff must be 0 (off) or {HP_RANGE[0]:g} ... {HP_RANGE[1]:g} Hz")
    if order not in ORDERS:
        raise ValueError(f"order must be one of {ORDERS}")
    return round(hp, 3), order


@functools.lru_cache(maxsize=1)
def _record():
    rec = np.loadtxt(DEFAULTS.input, delimiter=",", comments="#")
    return rec[:, 0], rec[:, 1]


@functools.lru_cache(maxsize=64)
def _motion(hp, order):
    """(build result, t1, x, v, a) at 1 kHz [s, m, m/s, m/s^2], as prep_motion makes it."""
    t, a = _record()
    r = pm.build(t, a, DEFAULTS.pga, DEFAULTS.pad_pre, DEFAULTS.pad_post, hp, order)
    return (r, *pm.resample(r["t"], r["u"]))


def current_profile():
    """Name, CRC and filter of the profile in firmware/src/motion_profile.h."""
    try:
        text = DEFAULTS.header.read_text()
        name = re.search(r'PROFILE_NAME "([^"]+)"', text).group(1)
        crc = re.search(r"PROFILE_CRC32 = (0x[0-9a-f]+)", text).group(1)
    except (OSError, AttributeError):
        return None
    m = re.search(r"HP ([\d.]+) Hz order (\d+)", text)
    return dict(name=name, crc=crc, hp=float(m.group(1)) if m else None, order=int(m.group(2)) if m else None)


def summary(hp, order, rail):
    """Original vs filtered displacement [mm] and acceleration [g] at the record's 50 Hz, and
    the numbers that decide whether the motion can be played. rail: start_mm, min_mm, max_mm."""
    hp, order = check(hp, order)
    r0 = _motion(0.0, 0)[0]
    r, t1, x, v, a = _motion(hp, order)
    x_mm = x * 1000
    steps = np.rint(x_mm * pm.USTEPS_PER_MM).astype(np.int64)
    sway = sosfiltfilt(butter(4, SPLIT_HZ, fs=pm.FS_OUT, output="sos"), x_mm)
    # acceleration: the scaled record vs the table command (1 kHz spline) at the record's samples
    acc_rec = r["a_scaled"] / G
    acc_cmd = a[np.rint(r["t"] * pm.FS_OUT).astype(int)] / G
    in_rec = (r["t"] >= r["t_rec"][0]) & (r["t"] <= r["t_rec"][1])
    lo, hi = float(x_mm.min()), float(x_mm.max())
    start = rail["start_mm"]
    stats = dict(
        stroke=hi - lo, up=hi, down=lo, rail_lo=start + lo, rail_hi=start + hi,
        fits=bool(rail["min_mm"] <= start + lo and start + hi <= rail["max_mm"]),
        # start position that centres the motion between the soft limits (None: never fits)
        start_fit=(rail["min_mm"] + rail["max_mm"] - lo - hi) / 2
        if hi - lo <= rail["max_mm"] - rail["min_mm"] else None,
        v_max=float(np.abs(v).max()), a_max=float(np.abs(a).max() / G),
        delta_max=int(np.abs(np.diff(steps)).max()),
        sway=float(np.abs(sway).max()), tremor=float(np.abs(x_mm - sway).max()),
        acc_corr=float(np.corrcoef(acc_rec[in_rec], acc_cmd[in_rec])[0, 1]),
    )
    rnd = lambda y: [round(float(u), 2) for u in y]  # noqa: E731
    return dict(hp=hp, order=order, rail=rail, record=list(r["t_rec"]), stats=stats,
                t=[round(float(u), 3) for u in r["t"]], orig=rnd(r0["u"] * 1000), filt=rnd(r["u"] * 1000),
                acc_orig=[round(float(u), 4) for u in acc_rec], acc_filt=[round(float(u), 4) for u in acc_cmd],
                current=current_profile(), u_cap=U_CAP_MM, rim=RIM_MM)


@functools.lru_cache(maxsize=64)
def fps(hp, order):
    """FPS simulator on the commanded table acceleration (about 2 s)."""
    hp, order = check(hp, order)
    _, t1, _, _, a = _motion(hp, order)
    out = fps_ref.simulate(*fps_ref.sphere(R_DISH), t1, a / G, dt=0.002, T=float(t1[-1]),
                           mu_s=MU_S, mu_k=MU_K)
    me = fps_ref.metrics(out)
    return dict(hp=hp, order=order, u_max=float(me["u_max"][0] * 1000), a_max=float(me["a_max_g"][0]),
                table_a_max=float(np.abs(a).max() / G), u_cap=U_CAP_MM, rim=RIM_MM)


def apply(hp, order, rail):
    """Write firmware/src/motion_profile.h, data/motion_1khz.csv and the plot for this filter."""
    hp, order = check(hp, order)
    args = pm.parser().parse_args([
        "--hp-hz", f"{hp:g}", "--hp-order", str(order), "--start-mm", f"{rail['start_mm']:g}",
        "--min-mm", f"{rail['min_mm']:g}", "--max-mm", f"{rail['max_mm']:g}"])
    try:
        out = pm.generate(args)
    except AssertionError as e:
        raise ValueError(f"not written: {e}") from None
    return out
