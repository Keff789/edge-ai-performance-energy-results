#!/usr/bin/env python3
"""hailo_vs_jetson_2ksps.pdf: point-sampling envelope Q95 at 2 kS/s vs window length, Hailo-10 vs Jetson.

Usage: plot_hailo_vs_jetson.py <hailo result dir> <scope_envelope.csv> [preview.png]
"""
import csv
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

out, jetson_csv = Path(sys.argv[1]), Path(sys.argv[2])
hailo = sorted((float(r["nominal_duration_s"]), float(r["envelope_Q95_pct"]))
               for r in csv.DictReader(open(out / "hailo_envelope.csv")) if int(float(r["rate_sps"])) == 2000)
jetson = sorted((float(r["nominal_duration_s"]), float(r["native_envelope_Q95_pct"]))
                for r in csv.DictReader(open(jetson_csv)) if int(float(r["rate_sps"])) == 2000)
plt.rcParams.update({"font.family": "serif", "font.size": 8, "axes.labelsize": 8, "xtick.labelsize": 8,
                     "ytick.labelsize": 8, "legend.fontsize": 8, "pdf.fonttype": 42,
                     "axes.spines.top": False, "axes.spines.right": False})
fig, ax = plt.subplots(figsize=(5.6, 2.4))
ax.axhline(1.0, color="#666666", lw=0.8, ls="--", zorder=1)
ax.axhline(0.5, color="#666666", lw=0.8, ls=":", zorder=1)
for pts, label, color, marker in ((jetson, "Jetson (12 workload/path groups)", "#257de0", "o"),
                                  (hailo, "Hailo-10 (2 workloads, PicoScope)", "#f47230", "s")):
    ax.plot([p[0] for p in pts], [p[1] for p in pts], color=color, lw=1.5, marker=marker, ms=4, label=label, zorder=3)
ax.set_xscale("log")
ax.set_yscale("log")
ax.set_xlabel("Window length (s)")
ax.set_ylabel("Envelope Q95 energy error (%)")
ax.text(ax.get_xlim()[1], 1.0, " 1 %", va="center", ha="left", color="#666666")
ax.text(ax.get_xlim()[1], 0.5, " 0.5 %", va="center", ha="left", color="#666666")
ax.grid(True, which="major", color="#e0e0e0", lw=0.5, zorder=0)
ax.legend(frameon=False, loc="upper right")
fig.tight_layout()
fig.savefig(out / "hailo_vs_jetson_2ksps.pdf")
if len(sys.argv) > 3:
    fig.savefig(sys.argv[3], dpi=200)
