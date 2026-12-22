"""Plot a .npz run written by collect_friction.py.

Usage: python view_file.py [path/to/run.npz]   (defaults to newest in runs/)
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt

runs_dir = Path(__file__).resolve().parent / "runs"

if len(sys.argv) > 1:
    path = Path(sys.argv[1])
else:
    files = sorted(runs_dir.glob("*.npz"))
    if not files:
        sys.exit(f"no .npz files in {runs_dir}")
    path = files[-1]

d = np.load(path)
load_t, load_n = d["load_t"], d["load_n"]
start_t, end_t = d["start_t"], d["end_t"]

if load_t.size == 0:
    sys.exit(f"{path.name}: no load samples")

t0 = load_t[0]
t = load_t - t0

print(f"{path.name}: {load_t.size} samples, {t[-1]:.2f}s, "
      f"~{load_t.size / max(t[-1], 1e-9):.1f} Hz, "
      f"{start_t.size} starts, {end_t.size} ends")

fig, ax = plt.subplots(figsize=(11, 5))
ax.plot(t, load_n, lw=0.8, label="load")
for i, s in enumerate(start_t - t0):
    ax.axvline(s, color="green", ls="--", lw=0.8, label="start" if i == 0 else None)
for i, e in enumerate(end_t - t0):
    ax.axvline(e, color="red", ls="--", lw=0.8, label="end" if i == 0 else None)
ax.set_xlabel("time (s)")
ax.set_ylabel("force (N)")
ax.set_title(path.name)
ax.grid(alpha=0.3)
ax.legend()
fig.tight_layout()
plt.show()
