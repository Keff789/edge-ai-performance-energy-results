#!/usr/bin/env python3
"""Re-aggregate the averaging checkpoints without cases whose sensor aperture leaves the measured support.

The main run (energy_averaging_models.py) clips apertures at the trace edges.
A window starting at t=0 then gets a shortened first aperture, and at 10 s the
single full-support window is clipped at both ends, which makes the full-aperture
error collapse towards the exact integral (an artefact, not a sensor property).

This program reads the stored per-case errors (records/*.npz), rebuilds the case
order of the main run (window -> rate -> phase, ineligible cases skipped),
and marks a case (window, rate, phase) as clipped if any full-aperture interval
[t_k - 1/rate, t_k] of that case extends outside [0, (n-1)/fs]. A clipped partial
aperture (140 us) implies a clipped full aperture, so this one case set is used
for all three models (point, partial, full): the comparison stays paired.

Consistency checks (must hold, else abort):
  * rebuilt eligible-case count == stored array length for every key;
  * geometric count of clipped apertures == the count stored by the main run,
    separately for full and partial.
No raw data are read except the parquet row count (metadata only).
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import energy_paper_checks as epc  # noqa: E402
import energy_averaging_report as rep  # noqa: E402

epc.dependencies()
import numpy as np  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

VERSION = "averaging-interior-1.0.0"


def _grid(start, stop, rate, phase):
    u0 = epc._snap_integer(start * rate - phase)
    u1 = epc._snap_integer(stop * rate - phase)
    left, right = math.ceil(u0), math.floor(u1)
    return u1, left, right, max(0, right - left + 1)


def analyse_record(args):
    record, settings, work = args
    name = f"{record['workload']}_{record['source']}_{record['run_id']}"
    saved = json.loads((Path(work) / "records" / (name + ".json")).read_text())
    arrays = np.load(Path(work) / "records" / (name + ".npz"))
    n = pq.ParquetFile(record["path"]).metadata.num_rows
    fs = epc.FS_NATIVE
    hi = (n - 1) / fs
    support_stop = saved["common_support_stop_s"]
    assert support_stop == min((n - 1) / fs, (int(round(n * epc.FS_REDUCED / fs)) - 1) / epc.FS_REDUCED)
    phases = np.arange(settings["offsets"], dtype=float) / settings["offsets"]
    tau = settings["tau_partial_s"]
    keep = {}           # "dur|rate" -> bool list in stored order
    clip_full = clip_partial = 0
    excluded = {}       # dur -> {"cases":..,"windows":set}
    for duration in settings["durations"]:
        windows = epc.make_windows(0., support_stop, duration, count=settings["windows"], max_shortfall_s=2e-6)
        for wi, w in enumerate(windows):
            start, stop = w["start_s"], w["stop_s"]
            for rate_i in settings["rates"]:
                if w["actual_duration_s"] * rate_i + 1e-9 < 3:
                    continue
                rate = float(rate_i)
                mask = keep.setdefault(f"{duration!r}|{rate_i}", [])
                for phase in phases:
                    phase = float(phase)
                    u1, left, right, n_target = _grid(start, stop, rate, phase)
                    if n_target < 4:
                        continue
                    last = right + 1 if u1 > right else right
                    ks = np.array(sorted({left, last}), dtype=np.float64)
                    t_k = (ks + phase) / rate
                    a_k = (ks - 1.0 + phase) / rate
                    nclip = int(np.count_nonzero((a_k < 0) | (a_k > hi) | (t_k < 0) | (t_k > hi)))
                    clip_full += nclip
                    if tau < 1.0 / rate:
                        kp = np.array([left, right], dtype=np.float64)
                        tp = (kp + phase) / rate
                        clip_partial += int(np.count_nonzero((tp - tau < 0) | (tp > hi)))
                    else:
                        clip_partial += nclip
                    mask.append(nclip == 0)
                    if nclip:
                        e = excluded.setdefault(repr(duration), {"cases": 0, "windows": set(), "n_windows": len(windows)})
                        e["cases"] += 1
                        e["windows"].add(wi)
    stored = saved["stats"]["clipped_apertures"]
    problems = []
    if stored.get("full") != clip_full:
        problems.append(f"full clipped {clip_full} != stored {stored.get('full')}")
    if stored.get("partial") != clip_partial:
        problems.append(f"partial clipped {clip_partial} != stored {stored.get('partial')}")
    per_record, per_record_all = {}, {}
    kept_cases = total_cases = 0
    for key in arrays.files:
        model, dur, rate = key.split("|")
        mask = np.asarray(keep.get(f"{dur}|{rate}", []), dtype=bool)
        vals = arrays[key]
        if len(mask) != len(vals):
            problems.append(f"{key}: rebuilt {len(mask)} cases, stored {len(vals)}")
            continue
        s = epc.summarize_errors(vals[mask])
        per_record[key] = {"q95": s["abs_q95_pct"], "n": s["n_valid"], "max": s["abs_max_pct"]}
        s_all = epc.summarize_errors(vals)
        if abs(s_all["abs_q95_pct"] - saved["per_record"][key]["q95"]) > 0:
            problems.append(f"{key}: all-case Q95 not reproduced")
        if model == "point":
            kept_cases += int(mask.sum())
            total_cases += len(mask)
    return {"workload": record["workload"], "source": record["source"], "run_id": record["run_id"],
            "status": "completed" if not problems else "failed", "problems": problems,
            "per_record": per_record, "clipped_full": clip_full, "clipped_partial": clip_partial,
            "cases_total": total_cases, "cases_kept": kept_cases,
            "excluded": {d: {"cases": v["cases"], "windows": sorted(v["windows"]), "n_windows": v["n_windows"]}
                         for d, v in excluded.items()}}


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--jobs", type=int, default=16)
    args = p.parse_args()
    settings = json.loads((args.work / "settings.json").read_text())
    records = json.loads((args.work / "input_inventory.json").read_text())["records"]
    with mp.get_context("fork").Pool(args.jobs) as pool:
        results = pool.map(analyse_record, [(r, settings, str(args.work)) for r in records])
    bad = [r for r in results if r["status"] != "completed"]
    for r in bad:
        print("PROBLEM", r["workload"], r["source"], r["run_id"], r["problems"][:5])
    if bad:
        raise SystemExit("consistency checks failed; nothing written")
    rows, env, failed, good = rep.aggregate(settings, results)
    args.out.mkdir(parents=True, exist_ok=True)
    gkeys = ["workload", "source", "model", "nominal_duration_s", "rate_sps", "hierarchical_Q95_pct", "n_records",
             "partial_uses_full_aperture"]
    ekeys = ["model", "nominal_duration_s", "rate_sps", "envelope_Q95_pct", "dominant_workload", "dominant_source",
             "n_groups", "partial_uses_full_aperture"]
    rep.write_csv(args.out / "averaging_groups.csv", rows, gkeys)
    rep.write_csv(args.out / "averaging_envelope.csv", env, ekeys)
    macros = [("AvgIntFullTwentyMs", "full", .02), ("AvgIntFullHundredMs", "full", .1), ("AvgIntFullOneS", "full", 1.),
              ("AvgIntPartialTwentyMs", "partial", .02), ("AvgIntPartialHundredMs", "partial", .1),
              ("AvgIntPartialOneS", "partial", 1.),
              ("AvgIntPointTwentyMs", "point", .02), ("AvgIntPointHundredMs", "point", .1),
              ("AvgIntPointOneS", "point", 1.)]
    lines = ["% generated by energy_averaging_interior.py; envelope Q95 in percent, 2 kS/s,",
             "% cases with a full aperture outside the measured support excluded (same cases for all models)"]
    for name, m, d in macros:
        lines.append(f"\\newcommand{{\\{name}}}{{{rep.get(env, m, d, 2000):.2f}}}  % {m}, 2 kS/s, {d} s")
    for name, d in (("AvgIntFullStableHundredMs", .1), ("AvgIntFullStableTwentyMs", .02),
                    ("AvgIntFullStableOneS", 1.)):
        r = rep.stable_min_rate(env, "full", d, settings["rates"])
        lines.append(f"\\newcommand{{\\{name}}}{{{rep.fmt_rate(r) if r else '---'}}}  % stable min rate full, <1 %, {d} s")
    (args.out / "averaging_numbers.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    excl = {}
    for r in results:
        for d, v in r["excluded"].items():
            e = excl.setdefault(d, {"cases": 0, "windows": set(), "n_windows": set()})
            e["cases"] += v["cases"]
            e["windows"].update(v["windows"])
            e["n_windows"].add(v["n_windows"])
    qa = {"program_version": VERSION, "records": len(results),
          "criterion": "case excluded if any full-aperture interval [t_k-1/rate, t_k] lies partly outside [0,(n-1)/fs]",
          "check_clipped_counts_match_main_run": True, "check_case_counts_match_npz": True,
          "check_all_case_q95_reproduced": True,
          "clipped_apertures": {"full": sum(r["clipped_full"] for r in results),
                                "partial": sum(r["clipped_partial"] for r in results)},
          "point_cases_total": sum(r["cases_total"] for r in results),
          "point_cases_kept": sum(r["cases_kept"] for r in results),
          "excluded_by_duration": {d: {"cases": v["cases"], "window_indices": sorted(v["windows"]),
                                       "windows_per_record": sorted(v["n_windows"])} for d, v in sorted(excl.items(), key=lambda x: float(x[0]))},
          "durations_without_values": [d for d in settings["durations"]
                                       if not any(e["nominal_duration_s"] == d for e in env)]}
    epc.write_json(args.out / "interior_qa.json", qa)
    print(json.dumps(qa, indent=1))
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
