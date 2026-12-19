#!/usr/bin/env python3
"""Track the FPS slider in a phone video and express it in run time and mm.

    python tools/track_slider.py VIDEO.mp4 --run runs/RUN.csv --pick   # first time: click the markers
    python tools/track_slider.py VIDEO.mp4 --run runs/RUN.csv          # reuses the saved colours

Setup: phone on a tripod standing on the floor/base (NOT on the deck), looking
across the rail so the rail is horizontal in the image. Two coloured stickers:
  S on the slider, D on the dish rim (moves with the deck),
both at roughly the same distance from the camera. Start recording before
the run starts and stop after it ends.

No ruler and no clap are needed: the dish marker D moves exactly like the
deck, and the run log has the executed deck position (pos_mm). Fitting
D(t_video) = c + k * pos_mm(t_video - offset) gives the time offset (video ->
run time) and the scale k [px/mm] (its sign also fixes the direction).
Then slider relative to dish = (S - D) / k, zeroed at the start of the run.

Output: VIDEO_track.csv with t_s (run time), x_mm (slider relative to the dish,
+ toward the idler, the simulator's x), deck_mm (deck from the video, a check
against the log); VIDEO.markers.json holds the picked colours.
"""

import argparse
import json
import pathlib

import cv2
import numpy as np

HUE_TOL, SV_TOL = 10, 70
NAMES = ("slider S", "dish D")


def hsv_range(hsv_patch):
    h, s, v = (np.median(hsv_patch[..., i]) for i in range(3))
    lo = [h - HUE_TOL, max(s - SV_TOL, 40), max(v - SV_TOL, 40)]
    hi = [h + HUE_TOL, 255, min(v + SV_TOL, 255)]
    return [int(x) for x in lo], [int(x) for x in hi]


def mask_for(hsv, rng):
    lo, hi = np.array(rng[0]), np.array(rng[1])
    if lo[0] < 0:   # hue wraps around (reds)
        return cv2.inRange(hsv, np.r_[0, lo[1:]], hi) | cv2.inRange(hsv, np.r_[180 + lo[0], lo[1:]], np.r_[180, hi[1:]])
    if hi[0] > 180:
        return cv2.inRange(hsv, lo, np.r_[180, hi[1:]]) | cv2.inRange(hsv, np.r_[0, lo[1:]], np.r_[hi[0] - 180, hi[1:]])
    return cv2.inRange(hsv, lo, hi)


def pick(video, t_pick):
    cap = cv2.VideoCapture(str(video))
    cap.set(cv2.CAP_PROP_POS_MSEC, t_pick * 1000)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise SystemExit("cannot read the video")
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    clicks = []

    def on_mouse(ev, x, y, *_):
        if ev == cv2.EVENT_LBUTTONDOWN and len(clicks) < 2:
            clicks.append((x, y))
            cv2.circle(frame, (x, y), 8, (255, 255, 255), 2)

    win = "click: 1) slider marker S  2) dish marker D   (any key when done)"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    cv2.setMouseCallback(win, on_mouse)
    while True:
        cv2.imshow(win, frame)
        if cv2.waitKey(30) >= 0 and len(clicks) == 2:
            break
    cv2.destroyAllWindows()
    markers = []
    for (x, y) in clicks:
        patch = hsv[max(0, y - 3):y + 4, max(0, x - 3):x + 4]
        markers.append(dict(xy=[x, y], hsv=hsv_range(patch)))
    return markers


def track(video, markers, show):
    cap = cv2.VideoCapture(str(video))
    pos = [np.array(m["xy"], float) for m in markers]
    t, xy = [], []
    win = 120  # search half-window [px] around the last position
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t.append(cap.get(cv2.CAP_PROP_POS_MSEC) / 1000)
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        row = []
        for i, m in enumerate(markers):
            mk = mask_for(hsv, m["hsv"])
            x0, y0 = (int(max(0, c - win)) for c in pos[i])
            sub = mk[y0:y0 + 2 * win, x0:x0 + 2 * win]
            cnts, _ = cv2.findContours(sub, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            c = max(cnts, key=cv2.contourArea) if cnts else None
            mo = cv2.moments(c) if c is not None and cv2.contourArea(c) > 15 else None
            if mo and mo["m00"] > 0:
                pos[i] = np.array([x0 + mo["m10"] / mo["m00"], y0 + mo["m01"] / mo["m00"]])
                row.append(pos[i].copy())
            else:
                row.append(np.array([np.nan, np.nan]))
            if show:
                cv2.circle(frame, tuple(int(v) for v in pos[i]), 10, (255, 255, 255), 2)
        xy.append(row)
        if show:
            cv2.imshow("tracking (q = quit)", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
    cap.release()
    cv2.destroyAllWindows()
    return np.array(t), np.array(xy)   # xy: (frames, marker, 2)


def fit_sync(t_vid, d_px, t_run, pos_run, max_offset):
    """Offset (run time = video time - offset) and px/mm from the dish marker."""
    good = np.isfinite(d_px)
    tv, dv = t_vid[good], d_px[good]
    dt_frame = np.median(np.diff(tv))
    n_need = 0.8 * (t_run[-1] - t_run[0]) / dt_frame   # most of the run must be in the video

    def score(off):
        tr = tv - off
        inside = (tr >= t_run[0]) & (tr <= t_run[-1])
        if inside.sum() < n_need:
            return -np.inf
        p = np.interp(tr[inside], t_run, pos_run)
        return abs(np.corrcoef(p, dv[inside])[0, 1]) if p.std() > 1.0 else -np.inf

    off = 0.0
    for lo, hi, step in ((-max_offset, max_offset, 0.05), (-0.1, 0.1, dt_frame / 8)):
        cands = off + np.arange(lo, hi, step)
        off = cands[int(np.argmax([score(o) for o in cands]))]
    r = score(off)
    if not np.isfinite(r):
        raise SystemExit("the video does not cover the run (start recording before 'run')")
    tr = tv - off
    inside = (tr >= t_run[0]) & (tr <= t_run[-1])
    p = np.interp(tr[inside], t_run, pos_run)
    k, c = np.polyfit(p, dv[inside], 1)
    resid = (dv[inside] - (c + k * p)) / abs(k)
    return off, k, c, r, np.sqrt(np.mean(resid**2))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("video", type=pathlib.Path)
    ap.add_argument("--run", type=pathlib.Path, required=True, help="CSV from cli/log_run.py")
    ap.add_argument("--pick", action="store_true", help="click the markers (else reuse VIDEO.markers.json)")
    ap.add_argument("--pick-time", type=float, default=1.0, help="video time [s] of the frame to click on")
    ap.add_argument("--show", action="store_true", help="show the tracking while it runs")
    ap.add_argument("--axis", default="x", choices=["x", "y"], help="image axis along the rail")
    args = ap.parse_args()

    mfile = args.video.with_suffix(".markers.json")
    if args.pick or not mfile.exists():
        markers = pick(args.video, args.pick_time)
        mfile.write_text(json.dumps(markers, indent=2))
    else:
        markers = json.loads(mfile.read_text())

    t_vid, xy = track(args.video, markers, args.show)
    ax = 0 if args.axis == "x" else 1
    s_px, d_px = xy[:, 0, ax], xy[:, 1, ax]
    lost = np.isnan(s_px) | np.isnan(d_px)
    print(f"video   {args.video.name}: {len(t_vid)} frames, {1 / np.median(np.diff(t_vid)):.1f} fps, "
          f"markers lost in {lost.sum()} frames")

    run = np.genfromtxt(args.run, delimiter=",", names=True)
    t_run, pos_run = run["t_s"], run["pos_mm"]
    off, k, c, r, res = fit_sync(t_vid, d_px, t_run, pos_run, max_offset=t_vid[-1])
    print(f"sync    run time = video time - {off:.3f} s   scale {abs(k):.3f} px/mm "
          f"(correlation {r:.4f}, deck residual {res:.2f} mm RMS)")
    if r < 0.98:
        print("        !! weak fit: check that D is on the dish/deck and the camera did not move")

    t_s = t_vid - off
    rel = (s_px - d_px) / k
    rest = (t_s >= 0) & (t_s < 1.0) & ~lost
    rel -= np.nanmedian(rel[rest]) if rest.any() else 0.0
    deck = (d_px - c) / k
    out = args.video.with_name(args.video.stem + "_track.csv")
    np.savetxt(out, np.column_stack([t_s, rel, deck]), fmt="%.5f", delimiter=",",
               header="t_s,x_mm,deck_mm", comments="")
    inside = (t_s >= 0) & (t_s <= t_run[-1]) & ~lost
    print(f"slider  u_max {np.nanmax(np.abs(rel[inside])):.1f} mm (relative to the dish, zeroed at t = 0..1 s)")
    print(f"wrote   {out.name}  ->  python tools/analyze_run.py {args.run} --track {out}")


if __name__ == "__main__":
    main()
