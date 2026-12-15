#!/usr/bin/env python3
"""averaging_vs_point.pdf: envelope Q95 error vs window length at 2 kS/s for point/partial/full."""
import csv
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

out = Path(sys.argv[1])
rows = list(csv.DictReader(open(out / "averaging_envelope.csv")))
plt.rcParams.update({"font.family": "serif", "font.size": 8, "axes.titlesize": 8, "axes.labelsize": 8,
                     "xtick.labelsize": 8, "ytick.labelsize": 8, "legend.fontsize": 8,
                     "pdf.fonttype": 42, "axes.spines.top": False, "axes.spines.right": False})
series = [("point", "Point sampling", "#257de0", "o"),
          ("partial", r"Partial aperture (140 $\mu$s)", "#f47230", "s"),
          ("full", "Full aperture (integrate-and-dump)", "#00b894", "^")]
fig, ax = plt.subplots(figsize=(5.6, 2.6))
ax.axhline(1.0, color="#666666", lw=0.8, ls="--", zorder=1)
ax.axhline(0.5, color="#666666", lw=0.8, ls=":", zorder=1)
for model, label, color, marker in series:
    pts = sorted((float(r["nominal_duration_s"]), float(r["envelope_Q95_pct"]))
                 for r in rows if r["model"] == model and int(float(r["rate_sps"])) == 2000)
    ax.plot([p[0] for p in pts], [p[1] for p in pts], color=color, lw=1.5, marker=marker, ms=4,
            label=label, zorder=3)
ax.set_xscale("log")
ax.set_yscale("log")
ax.set_xlabel("Window length (s)")
ax.set_ylabel("Envelope Q95 energy error (%)")
ax.text(ax.get_xlim()[1], 1.0, " 1 %", va="center", ha="left", color="#666666")
ax.text(ax.get_xlim()[1], 0.5, " 0.5 %", va="center", ha="left", color="#666666")
ax.grid(True, which="major", color="#e0e0e0", lw=0.5, zorder=0)
ax.legend(frameon=False, loc="lower left")
fig.tight_layout()
fig.savefig(out / "averaging_vs_point.pdf")
if len(sys.argv) > 2:
    fig.savefig(sys.argv[2], dpi=200)  # preview PNG outside the repo
