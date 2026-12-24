"""Plot and overlay .npz runs written by collect_friction.py.

Usage: python view_file.py [run.npz ...]   (no paths = opens a file picker)

In the picker, Cmd/Shift-click to select several files. With more than one run,
each is shifted so that its drag starts at t = 0.
"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple
import numpy as np
import matplotlib.pyplot as plt

runs_dir = Path(__file__).resolve().parent / "runs"


class Run(NamedTuple):
    name: str
    info: str
    load_t: np.ndarray
    load_n: np.ndarray
    start_t: np.ndarray
    end_t: np.ndarray


# The native macOS dialog: this Python has no tkinter.
PICKER = """
on run argv
    set picked to choose file with prompt "Select runs to overlay" of type {"npz"} \
        default location (POSIX file (item 1 of argv)) with multiple selections allowed
    set out to ""
    repeat with f in picked
        set out to out & POSIX path of f & linefeed
    end repeat
    return out
end run
"""


def pick_files() -> list[Path]:
    """Ask for runs. Empty if the dialog is cancelled."""
    result = subprocess.run(["osascript", "-e", PICKER, str(runs_dir)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        if "-128" not in result.stderr:  # -128 = cancelled
            sys.exit(f"file picker failed: {result.stderr.strip()}")
        return []
    return sorted(Path(n) for n in result.stdout.splitlines() if n)


def load_run(path: Path) -> Run | None:
    d = np.load(path)
    load_t = d["load_t"]
    if load_t.size == 0:
        print(f"{path.name}: no load samples, skipped")
        return None

    # Runs saved before these were recorded don't have them.
    speed = float(d["speed_mm_s"]) if "speed_mm_s" in d else np.nan
    suffix = str(d["suffix"]) if "suffix" in d else ""
    info = f"speed: {'unknown' if np.isnan(speed) else f'{speed:g} mm/s'}"
    if suffix:
        info += f", suffix: {suffix}"

    run = Run(path.name, info, load_t, d["load_n"], d["start_t"], d["end_t"])
    duration = load_t[-1] - load_t[0]
    print(f"{run.name}: {load_t.size} samples, {duration:.2f}s, "
          f"~{load_t.size / max(duration, 1e-9):.1f} Hz, "
          f"{run.start_t.size} starts, {run.end_t.size} ends, {info}")
    return run


paths = [Path(a) for a in sys.argv[1:]] or pick_files()
if not paths:
    sys.exit("no files selected")
runs = [r for r in map(load_run, paths) if r is not None]
if not runs:
    sys.exit("nothing to plot")
overlay = len(runs) > 1

fig, ax = plt.subplots(figsize=(11, 5))
for run in runs:
    # Overlaid runs line up on the drag start; a single run starts at its first sample.
    t0 = run.start_t[0] if overlay and run.start_t.size else run.load_t[0]
    line, = ax.plot(run.load_t - t0, run.load_n, lw=0.8,
                    label=f"{run.name} ({run.info})" if overlay else "load")
    # Markers take the trace's color when overlaid: dashed = start, dotted = end.
    for i, s in enumerate(run.start_t - t0):
        ax.axvline(s, color=line.get_color() if overlay else "green", ls="--", lw=0.8,
                   label="start" if i == 0 and not overlay else None)
    for i, e in enumerate(run.end_t - t0):
        ax.axvline(e, color=line.get_color() if overlay else "red",
                   ls=":" if overlay else "--", lw=0.8,
                   label="end" if i == 0 and not overlay else None)

if overlay:
    ax.set_xlabel("time from drag start (s)")
    ax.set_title(f"{len(runs)} runs (dashed = start, dotted = end)")
    ax.legend(fontsize="small")
else:
    ax.set_xlabel("time (s)")
    ax.set_title(f"{runs[0].name}\n{runs[0].info}")
    ax.legend()
ax.set_ylabel("force (N)")
ax.grid(alpha=0.3)
fig.tight_layout()
plt.show()
