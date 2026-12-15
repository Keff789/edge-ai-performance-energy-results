#!/usr/bin/env python3
"""Aggregate energy_averaging_models checkpoints: hierarchy, envelope, LaTeX macros, manifest.

Hierarchy identical to energy_paper_checks.scope_summaries (native branch):
Q95 per physical recording over windows x offsets, Q95 over recordings per
workload x source (numpy 'linear'), envelope = max over the 12 groups.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import energy_paper_checks as epc  # noqa: E402

epc.dependencies()
import numpy as np  # noqa: E402


def load(work):
    settings = json.loads((work / "settings.json").read_text())
    recs = []
    for f in sorted((work / "records").glob("*.json")):
        r = json.loads(f.read_text())
        recs.append(r)
    return settings, recs


def aggregate(settings, recs):
    failed = [r for r in recs if r.get("status") != "completed"]
    good = [r for r in recs if r.get("status") == "completed"]
    groups = {}
    for r in good:
        for key, v in r["per_record"].items():
            model, dur, rate = key.split("|")
            if v["n"]:
                groups.setdefault((r["workload"], r["source"], model, float(dur), int(rate)), {})[r["run_id"]] = v["q95"]
    rows = []
    for (w, s, m, d, rate), per in sorted(groups.items()):
        q = float(np.quantile(list(per.values()), .95, method="linear"))
        rows.append({"workload": w, "source": s, "model": m, "nominal_duration_s": d, "rate_sps": rate,
                     "hierarchical_Q95_pct": q, "n_records": len(per),
                     "partial_uses_full_aperture": (m == "partial" and not settings["tau_partial_s"] < 1.0 / rate)})
    env = []
    for m in settings["models"]:
        for d in settings["durations"]:
            for rate in settings["rates"]:
                sel = [r for r in rows if r["model"] == m and r["nominal_duration_s"] == d and r["rate_sps"] == rate]
                if not sel:
                    continue
                top = max(sel, key=lambda r: r["hierarchical_Q95_pct"])
                env.append({"model": m, "nominal_duration_s": d, "rate_sps": rate,
                            "envelope_Q95_pct": top["hierarchical_Q95_pct"],
                            "dominant_workload": top["workload"], "dominant_source": top["source"],
                            "n_groups": len(sel),
                            "partial_uses_full_aperture": top["partial_uses_full_aperture"]})
    return rows, env, failed, good


def write_csv(path, rows, keys):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: (repr(v) if isinstance(v, float) else v) for k, v in r.items() if k in keys})


def fmt_rate(rate):
    if rate < 1000:
        return f"{rate}\\,S/s"
    k = rate / 1000
    return (f"{int(k)}" if k == int(k) else f"{k:g}") + "\\,kS/s"


def stable_min_rate(env, model, duration, rates, limit=1.0):
    vals = {r["rate_sps"]: r["envelope_Q95_pct"] for r in env if r["model"] == model and r["nominal_duration_s"] == duration}
    tested = [r for r in sorted(rates) if r in vals]
    best = None
    for rate in reversed(tested):
        if vals[rate] < limit:
            best = rate
        else:
            break
    return best


def get(env, model, d, rate):
    for r in env:
        if r["model"] == model and r["nominal_duration_s"] == d and r["rate_sps"] == rate:
            return r["envelope_Q95_pct"]
    raise KeyError((model, d, rate))


def write_manifest(args, settings, good, out):
    import datetime
    import hashlib
    import importlib.metadata
    import platform
    repo = HERE.parents[2]

    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True).stdout.strip()

    def stamp(path):
        st = Path(path).stat()
        return {"path": str(Path(path).resolve()), "bytes": st.st_size, "mtime_ns": st.st_mtime_ns,
                "mtime_utc": datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).isoformat()}

    inv = json.loads((args.work / "input_inventory.json").read_text())
    inputs = sorted((stamp(r["path"]) for r in inv["records"]), key=lambda s: s["path"])
    # compare to the inputs of the published native run (relative paths there)
    original = {}
    audit = repo / "results/energy-measurement/data/reconstruction/scopes/record_audit.jsonl"
    for line in open(audit):
        r = json.loads(line)
        original[r["input"]["path"].split("tek_scope_comparison/")[1]] = (r["input"]["bytes"], r["input"]["mtime_ns"])
    match = [original.get(s["path"].split("tek_scope_comparison/")[1]) == (s["bytes"], s["mtime_ns"]) for s in inputs]
    timing = json.loads((args.work / "run_timing.json").read_text()) if (args.work / "run_timing.json").exists() else {}
    programs = {}
    for name in ("energy_paper_checks.py", "energy_averaging_models.py", "energy_averaging_report.py",
                 "plot_averaging_vs_point.py", "test_energy_averaging_models.py"):
        p = HERE / name
        programs[name] = {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                          "git_tracked": bool(git("ls-files", str(p.relative_to(repo))))}
    manifest = {
        "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "git_commit": git("rev-parse", "HEAD"), "git_branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "git_status_porcelain": git("status", "--porcelain").splitlines(),
        "note": "averaging scripts are new, uncommitted files on top of git_commit; energy_paper_checks.py unchanged",
        "program_version": settings["program_version"],
        "energy_paper_checks_version": settings["energy_paper_checks_version"],
        "energy_paper_checks_md5": settings["energy_paper_checks_md5"],
        "programs": programs, "settings": settings,
        "python": sys.version, "platform": platform.platform(), "host": platform.node(),
        "packages": {n: importlib.metadata.version(n) for n in ("numpy", "scipy", "soxr", "pyarrow", "pyyaml")},
        "input_files": inputs, "n_input_files": len(inputs),
        "inputs_identical_to_published_native_run_bytes_and_mtime": all(match) and len(match) == len(original),
        "runtime": {"wall_s": timing.get("wall_s"), "started_unix": timing.get("started_unix"),
                    "finished_unix": timing.get("finished_unix"),
                    "sum_record_cpu_s": sum(r["elapsed_s"] for r in good), "parallel_jobs": args.jobs,
                    "note": "wall_s covers only the last invocation of the main run"},
        "work_directory": str(args.work.resolve())}
    epc.write_json(out / "run_manifest.json", manifest)
    print("manifest: inputs identical to published native run:",
          manifest["inputs_identical_to_published_native_run_bytes_and_mtime"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--out", type=Path)
    p.add_argument("--step0", action="store_true")
    p.add_argument("--jobs", type=int, default=None, help="worker count used for the main run (manifest only)")
    p.add_argument("--reference-envelope", type=Path)
    args = p.parse_args()
    settings, recs = load(args.work)
    rows, env, failed, good = aggregate(settings, recs)
    print(f"records completed={len(good)} failed={len(failed)}")
    for r in failed:
        print("FAILED", r["workload"], r["source"], r["run_id"], r.get("error"))
    if args.step0:
        expected = {.02: 11.23, .1: 3.96, 1.: 1.19, 10.: .43}
        ok = True
        for d, e in expected.items():
            v = get(env, "point", d, 2000)
            dom = [r for r in env if r["model"] == "point" and r["nominal_duration_s"] == d and r["rate_sps"] == 2000][0]
            dev = abs(round(v, 2) - e)
            ok &= dev <= .01 + 1e-12
            print(f"T={d:5} s  envelope={v:.6f} %  rounded={v:.2f}  expected={e:.2f}  |dev|={dev:.4f} pp  "
                  f"groups={dom['n_groups']} dominant={dom['dominant_workload']}/{dom['dominant_source']}")
        print("STEP0", "PASS" if ok else "FAIL")
        return 0 if ok else 3
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    gkeys = ["workload", "source", "model", "nominal_duration_s", "rate_sps", "hierarchical_Q95_pct", "n_records",
             "partial_uses_full_aperture"]
    ekeys = ["model", "nominal_duration_s", "rate_sps", "envelope_Q95_pct", "dominant_workload", "dominant_source",
             "partial_uses_full_aperture"]
    write_csv(out / "averaging_groups.csv", rows, gkeys)
    write_csv(out / "averaging_envelope.csv", env, ekeys)
    macros = [("AvgFullTwentyMs", "full", .02, "full, 2 kS/s, 20 ms"),
              ("AvgFullHundredMs", "full", .1, "full, 2 kS/s, 100 ms"),
              ("AvgFullOneS", "full", 1., "full, 2 kS/s, 1 s"),
              ("AvgPartialTwentyMs", "partial", .02, "partial 140 us, 2 kS/s, 20 ms"),
              ("AvgPartialHundredMs", "partial", .1, "partial 140 us, 2 kS/s, 100 ms"),
              ("AvgPartialOneS", "partial", 1., "partial 140 us, 2 kS/s, 1 s")]
    lines = ["% generated by energy_averaging_report.py; envelope Q95 in percent"]
    for name, m, d, c in macros:
        lines.append(f"\\newcommand{{\\{name}}}{{{get(env, m, d, 2000):.2f}}}  % {c}")
    for name, d, c in (("AvgFullStableHundredMs", .1, "100 ms"), ("AvgFullStableTwentyMs", .02, "20 ms")):
        r = stable_min_rate(env, "full", d, settings["rates"])
        lines.append(f"\\newcommand{{\\{name}}}{{{fmt_rate(r) if r else '---'}}}  % stable min rate full, <1 %, {c}")
    (out / "averaging_numbers.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # point model must reproduce the published native envelope on every cell
    if args.reference_envelope:
        ref = {}
        with open(args.reference_envelope) as f:
            for r in csv.DictReader(f):
                ref[(float(r["nominal_duration_s"]), int(float(r["rate_sps"])))] = float(r["native_envelope_Q95_pct"])
        diffs = [abs(r["envelope_Q95_pct"] - ref[(r["nominal_duration_s"], r["rate_sps"])])
                 for r in env if r["model"] == "point" and (r["nominal_duration_s"], r["rate_sps"]) in ref]
        missing = [k for k in ref if not any(r["model"] == "point" and (r["nominal_duration_s"], r["rate_sps"]) == k for r in env)]
        print(f"point vs published native envelope: cells={len(diffs)} max|diff|={max(diffs):.3e} pp missing={missing}")
    # QA summary
    viol = [(r["workload"], r["source"], r["run_id"], v) for r in good for v in r["stats"]["bound_violations"]]
    qa = {"records_completed": len(good), "records_failed": len(failed),
          "bound_checks": sum(r["stats"]["bound_checks"] for r in good),
          "bound_violations": len(viol), "bound_violation_examples": viol[:50],
          "max_error_to_bound_ratio": max(r["stats"]["max_bound_ratio"] for r in good),
          "max_rel_cum_vs_linear_integral": max(r["stats"]["max_rel_cum_vs_linear_integral"] for r in good),
          "clipped_apertures": {m: sum(r["stats"]["clipped_apertures"].get(m, 0) for r in good) for m in ("full", "partial")},
          "ineligible_cases_per_record": sorted({r["stats"]["ineligible_cases"] for r in good}),
          "partial_fallback_full_rates": sorted({x for r in good for x in r["stats"]["partial_fallback_full_rates"]}),
          "unavailable_durations": sorted({d for r in good for d in r["stats"]["unavailable_durations_s"]})}
    epc.write_json(out / "averaging_qa.json", qa)
    print(json.dumps({k: v for k, v in qa.items() if k != "bound_violation_examples"}, indent=1))
    write_manifest(args, settings, good, out)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
