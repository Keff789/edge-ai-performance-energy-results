#!/usr/bin/env python3
"""Point-sampling reconstruction of the Hailo-10 5-MS/s traces with the Jetson criterion.

Read-only on the inputs. Uses energy_paper_checks.py v1.0.1 unchanged (imported):
sampled_window_energy (endpoint 'source', min_samples=4), linear_window_integral,
make_windows, summarize_errors. Windows (9 durations, up to 16 each) are placed
inside the YAML start_stop_idx execution interval, 19 rates, 64 offsets.
Hierarchy: Q95 per recording over windows x offsets, Q95 over the 15 recordings
per workload (linear), envelope = max over workloads (only the Pico path exists).
Stored power in W is used as is (no recalibration, as in the Hailo PSD adapter).

Usage: hailo_point_reconstruction.py --root <power_measurements>/hailo_sweep --out <work dir>
       [--jobs 15] [--aggregate-only]
Writes records/*.json (checkpoints), hailo_groups.csv, hailo_envelope.csv,
hailo_persistent_minima.csv, hailo_record_audit.jsonl and hailo_summary.json.
"""
import argparse
import csv
import json
import math
import multiprocessing as mp
from pathlib import Path
import sys
import time
import traceback

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import energy_paper_checks as epc  # noqa: E402

epc.dependencies()
import numpy as np  # noqa: E402

VERSION = "hailo-point-1.0.0"
FS = epc.FS_NATIVE
WORKLOADS = ("gemm", "yolo")


def run(args):
    workload, run_id, root, out = args
    target = Path(out) / "records" / f"{workload}_{run_id}.json"
    begin = time.monotonic()
    try:
        d = Path(root) / workload / "5000000Sps" / str(run_id)
        npy, yml = d / "oscilloscope.npy", d / "results.yaml"
        stamp = epc.file_stamp(npy)
        power = np.asarray(np.load(npy, mmap_mode="r", allow_pickle=False), dtype=np.float64)
        if not np.isfinite(power).all():
            raise ValueError("non-finite samples")
        meta = epc.parse_fp16_yaml(yml, len(power))
        if meta["status"] != "ok":
            raise ValueError(meta.get("reason"))
        if float(meta["sample_rate_sps"]) != FS:
            raise ValueError("rate mismatch")
        t0, t1 = meta["start_idx"] / FS, meta["stop_idx"] / FS
        e_interval = epc.linear_window_integral(power, FS, t0, t1)
        errors, n_windows = {}, 0
        for duration in epc.FULL_DURATIONS:
            for w in epc.make_windows(t0, t1, duration, count=16):
                ref = epc.linear_window_integral(power, FS, w["start_s"], w["stop_s"])
                n_windows += 1
                for rate in epc.FULL_RATES:
                    if w["actual_duration_s"] * rate + 1e-9 < 3:
                        continue
                    for k in range(64):
                        try:
                            e, _ = epc.sampled_window_energy(power, FS, w["start_s"], w["stop_s"], rate,
                                                             k / 64, "source", 4)
                        except epc.IneligibleWindow:
                            continue
                        errors.setdefault(f"{duration!r}|{rate}", []).append(100 * (e - ref) / ref)
        q = {key: epc.summarize_errors(v) for key, v in errors.items()}
        result = {"workload": workload, "run_id": run_id, "input": stamp, "yaml": epc.file_stamp(yml),
                  "status": "completed", "n_samples": len(power), "interval_s": [t0, t1],
                  "yaml_energy_J": meta.get("reported_energy_J"), "interval_integral_J": e_interval,
                  "duration_consistency": meta.get("duration_consistency"), "n_windows": n_windows,
                  "per_record": {k: {"q95": s["abs_q95_pct"], "max": s["abs_max_pct"], "n": s["n_valid"]}
                                 for k, s in q.items()},
                  "elapsed_s": time.monotonic() - begin}
    except Exception as exc:
        result = {"workload": workload, "run_id": run_id, "status": "failed", "error": str(exc),
                  "traceback": traceback.format_exc()}
    epc.write_json(target, result)
    return f"{workload}_{run_id}", result["status"], result.get("elapsed_s", result.get("error"))


def aggregate(out):
    recs = [json.loads(p.read_text()) for p in sorted((out / "records").glob("*.json"))]
    good = [r for r in recs if r["status"] == "completed"]
    groups = {}
    for r in good:
        for key, v in r["per_record"].items():
            if v["n"]:
                d, rate = key.split("|")
                groups.setdefault((r["workload"], float(d), int(rate)), []).append(v["q95"])
    grows = [{"workload": w, "nominal_duration_s": d, "rate_sps": rate, "n_records": len(v),
              "hierarchical_Q95_pct": float(np.quantile(v, .95, method="linear"))}
             for (w, d, rate), v in sorted(groups.items())]
    env = []
    for d in epc.FULL_DURATIONS:
        for rate in epc.FULL_RATES:
            sel = [g for g in grows if g["nominal_duration_s"] == d and g["rate_sps"] == rate]
            if sel:
                top = max(sel, key=lambda g: g["hierarchical_Q95_pct"])
                env.append({"nominal_duration_s": d, "rate_sps": rate, "envelope_Q95_pct": top["hierarchical_Q95_pct"],
                            "dominant_workload": top["workload"], "n_groups": len(sel)})
    for name, rows in (("hailo_groups.csv", grows), ("hailo_envelope.csv", env)):
        with open(out / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    # persistent minimum rate (all higher tested rates pass) per duration and criterion
    pers = []
    for d in epc.FULL_DURATIONS:
        vals = {e["rate_sps"]: e["envelope_Q95_pct"] for e in env if e["nominal_duration_s"] == d}
        row = {"nominal_duration_s": d}
        for lim in (1.0, 0.5):
            best = None
            for rate in sorted(vals, reverse=True):
                if vals[rate] <= lim:
                    best = rate
                else:
                    break
            row[f"persistent_{lim}pct_sps"] = best
        pers.append(row)
    with open(out / "hailo_persistent_minima.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(pers[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(pers)
    yaml_dev = [100 * (r["interval_integral_J"] / r["yaml_energy_J"] - 1) for r in good if r.get("yaml_energy_J")]
    def rel(stamp):
        s = dict(stamp)
        s["path"] = "external-measurements/" + s["path"].split("power_measurements/", 1)[1]
        return s
    with open(out / "hailo_record_audit.jsonl", "w") as f:
        for r in good:
            a = {k: v for k, v in r.items() if k not in ("input", "yaml")}
            a["input"], a["yaml"] = rel(r["input"]), rel(r["yaml"])
            f.write(json.dumps(a, sort_keys=True) + "\n")
    epc.write_json(out / "hailo_summary.json", {
        "program_version": VERSION, "energy_paper_checks_version": epc.VERSION,
        "records_completed": len(good), "records_failed": len(recs) - len(good),
        "rates": list(epc.FULL_RATES), "durations": list(epc.FULL_DURATIONS), "windows": 16, "offsets": 64,
        "endpoint_mode": "source", "min_samples": 4, "quantile_method": "linear",
        "window_span": "YAML start_stop_idx execution interval", "power": "stored W, no recalibration",
        "interval_integral_vs_yaml_energy_pct": [min(yaml_dev), max(yaml_dev)],
        "duration_consistency": sorted({r["duration_consistency"] for r in good}),
        "persistent_minimum_rule": "lowest tested rate from which every higher tested rate has envelope <= limit",
        "sum_record_cpu_s": sum(r["elapsed_s"] for r in good)})
    print(f"records completed={len(good)} failed={len(recs) - len(good)}")
    print(f"interval integral vs YAML energy: min {min(yaml_dev):+.4f} %, max {max(yaml_dev):+.4f} %")
    print("duration_consistency:", sorted({r["duration_consistency"] for r in good}))
    print("\nEnvelope at 2 kS/s:")
    for e in env:
        if e["rate_sps"] == 2000:
            print(f"  T={e['nominal_duration_s']:>5} s  {e['envelope_Q95_pct']:.3f} %  ({e['dominant_workload']})")
    print("\nPersistent minima:")
    for p in pers:
        print("  ", p)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--jobs", type=int, default=15)
    p.add_argument("--aggregate-only", action="store_true")
    a = p.parse_args()
    out = Path(a.out)
    if not a.aggregate_only:
        todo = []
        for w in WORKLOADS:
            for i in range(15):
                t = out / "records" / f"{w}_{i}.json"
                if t.exists() and json.loads(t.read_text()).get("status") == "completed":
                    continue
                todo.append((w, i, a.root, str(out)))
        epc.log(f"{len(todo)} recordings to compute, {a.jobs} jobs")
        start = time.time()
        with mp.get_context("fork").Pool(a.jobs, maxtasksperchild=1) as pool:
            for k, (name, status, info) in enumerate(pool.imap_unordered(run, todo), 1):
                epc.log(f"[{k}/{len(todo)}] {name}: {status} {info}")
        epc.write_json(out / "run_timing.json", {"wall_s": time.time() - start, "jobs": a.jobs})
    aggregate(out)


if __name__ == "__main__":
    main()
