#!/usr/bin/env python3
"""Averaging sensor models next to the point-sampling emulation of energy_paper_checks v1.0.1.

Models (all on the native 5 MS/s scope power, identical windows/rates/offsets):
  point    : energy_paper_checks.sampled_window_energy (unchanged, endpoint_mode='source').
  full     : integrate-and-dump. Sample k = mean of the native piecewise-linear
             interpolant over [t_k - D, t_k], D = 1/rate. Energy = sum_k S_k * |[t_k-D,t_k] n [t0,t1]|.
  partial  : sample k = mean over [t_k - tau, t_k], tau = 140 us, only if tau < D;
             integration exactly like point sampling (trapezoid, 'source' endpoints).
             If tau >= D the full model is used and the result is flagged.

The program energy_paper_checks.py is imported, not modified. Point-sampling
methodology is therefore unchanged by construction.

Support convention (documented, counted): an aperture that extends beyond the
measured source support [0, (n-1)/fs] is clipped to that support; no extrapolation.
Eligibility uses the same in-window target-sample count as point sampling
(min_samples=4), so all three models are evaluated on identical eligible cases.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import energy_paper_checks as epc  # noqa: E402

epc.dependencies()
import numpy as np  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

VERSION = "averaging-1.0.0"
TAU_PARTIAL_S = 140e-6
MODELS = ("point", "partial", "full")
_BLOCK = epc._BLOCK
IneligibleWindow = epc.IneligibleWindow


# ---------------------------------------------------------------------------
# cumulative integral of the piecewise-linear interpolant
# ---------------------------------------------------------------------------
def cumulative_integral(power, block=4_000_000):
    """C[i] = integral of the linear interpolant from sample 0 to sample i, in W*samples.

    float64, built blockwise (local cumsum + carry) so that each element carries
    only one rounding at the magnitude of the running total.
    """
    y = epc._array(power)
    n = len(y)
    c = np.empty(n, dtype=np.float64)
    c[0] = 0.0
    carry = 0.0
    for first in range(0, n - 1, block):
        last = min(first + block, n - 1)
        seg = np.asarray(y[first:last + 1], dtype=np.float64)
        inc = 0.5 * (seg[:-1] + seg[1:])
        local = np.cumsum(inc)
        c[first + 1:last + 1] = carry + local
        carry = float(c[last])
    if not np.isfinite(carry):
        raise ValueError("Non-finite cumulative integral.")
    return c


def _cum_at(power, cum, fs, times_s, clip=True):
    """Cumulative integral (joules) at arbitrary times, exact for the linear interpolant."""
    n = len(power)
    x = np.asarray(times_s, dtype=np.float64) * fs
    if clip:
        x = np.clip(x, 0.0, n - 1)
    else:
        x = epc._positions(times_s, fs, n)
    i = np.minimum(np.floor(x).astype(np.int64), n - 2)
    f = x - i
    yl = np.asarray(power[i], dtype=np.float64)
    yr = np.asarray(power[i + 1], dtype=np.float64)
    return (cum[i] + f * yl + 0.5 * f * f * (yr - yl)) / fs


def _aperture_means(power, cum, fs, a_s, b_s):
    """Mean of the interpolant over [a,b], each clipped to measured support; returns (means, n_clipped)."""
    n = len(power)
    lo, hi = 0.0, (n - 1) / fs
    a_c = np.clip(a_s, lo, hi)
    b_c = np.clip(b_s, lo, hi)
    clipped = int(np.count_nonzero((a_c != a_s) | (b_c != b_s)))
    width = b_c - a_c
    if np.any(width < 0):
        raise IneligibleWindow("Aperture has no measured support.")
    degenerate = width == 0
    safe = np.where(degenerate, 1.0, width)
    means = (_cum_at(power, cum, fs, b_c) - _cum_at(power, cum, fs, a_c)) / safe
    if np.any(degenerate):
        # aperture entirely outside support except one boundary point (e.g. t_k = 0):
        # limit of the mean = instantaneous interpolated value at that point
        means = np.where(degenerate, epc._sample_at(power, fs, np.where(degenerate, b_c, 0.0)), means)
    if not np.all(np.isfinite(means)):
        raise ValueError("Non-finite aperture mean.")
    return means, clipped


def _grid_setup(power, fs, start_s, stop_s, rate_sps, phase_fraction, min_samples):
    """Same validation and target-grid indices as sampled_window_energy."""
    y, fs, rate = epc._array(power), epc._positive_rate(fs), epc._positive_rate(rate_sps)
    phase = float(phase_fraction)
    if not math.isfinite(phase) or not 0 <= phase < 1:
        raise ValueError("phase_fraction must lie in [0,1).")
    if rate > fs * (1 + 8 * np.finfo(float).eps):
        raise ValueError("Target rate may not exceed the source representation rate.")
    if not isinstance(min_samples, (int, np.integer)) or min_samples < 0:
        raise ValueError("min_samples must be a non-negative integer.")
    start_s, stop_s = float(start_s), float(stop_s)
    if not start_s < stop_s:
        raise ValueError("A positive-duration window is required.")
    epc._positions([start_s, stop_s], fs, len(y))
    u0 = epc._snap_integer(start_s * rate - phase)
    u1 = epc._snap_integer(stop_s * rate - phase)
    left, right = math.ceil(u0), math.floor(u1)
    n_target = max(0, right - left + 1)
    if n_target < min_samples:
        raise IneligibleWindow(f"Only {n_target} in-window target samples; minimum is {min_samples}.")
    return y, fs, rate, phase, start_s, stop_s, u0, u1, left, right, n_target


def full_aperture_window_energy(power, fs, start_s, stop_s, rate_sps, phase_fraction=0.0,
                                min_samples=4, cum=None, info=None):
    """Integrate-and-dump sensor: S_k = mean over [t_k - 1/rate, t_k]; rectangle rule with overlap weights.

    Returns (energy_J, n_target) like sampled_window_energy. n_target counts
    in-window grid points (identical eligibility to point sampling).
    """
    y, fs, rate, phase, start_s, stop_s, u0, u1, left, right, n_target = _grid_setup(
        power, fs, start_s, stop_s, rate_sps, phase_fraction, min_samples)
    if cum is None:
        cum = cumulative_integral(y)
    # samples whose aperture (t_{k-1}, t_k] overlaps the window: k = left .. last
    last = right + 1 if u1 > right else right
    total = 0.0
    clipped = 0
    for first in range(left, last + 1, _BLOCK):
        k = np.arange(first, min(first + _BLOCK, last + 1), dtype=np.float64)
        t_k = (k + phase) / rate
        a_k = (k - 1.0 + phase) / rate
        means, c = _aperture_means(y, cum, fs, a_k, t_k)
        clipped += c
        overlap = np.minimum(t_k, stop_s) - np.maximum(a_k, start_s)
        overlap = np.maximum(overlap, 0.0)
        total += float(np.sum(means * overlap, dtype=np.float64))
    if info is not None:
        info["clipped_apertures"] = info.get("clipped_apertures", 0) + clipped
    if not math.isfinite(total):
        raise ValueError("Non-finite full-aperture integral.")
    return float(total), n_target


def partial_aperture_window_energy(power, fs, start_s, stop_s, rate_sps, phase_fraction=0.0,
                                   min_samples=4, tau_s=TAU_PARTIAL_S, cum=None, info=None):
    """Partial aperture: S_k = mean over [t_k - tau, t_k] (tau < 1/rate), then point-sampling trapezoid.

    Endpoints as in endpoint_mode='source' (instantaneous interpolated source power
    at t0 and t1). If tau >= 1/rate the full-aperture model is used instead.
    Returns (energy_J, n_target, model_used) with model_used in {'partial','full'}.
    """
    rate = epc._positive_rate(rate_sps)
    if not tau_s < 1.0 / rate:
        e, n = full_aperture_window_energy(power, fs, start_s, stop_s, rate, phase_fraction,
                                           min_samples, cum=cum, info=info)
        return e, n, "full"
    y, fs, rate, phase, start_s, stop_s, u0, u1, left, right, n_target = _grid_setup(
        power, fs, start_s, stop_s, rate_sps, phase_fraction, min_samples)
    if cum is None:
        cum = cumulative_integral(y)
    p0, p1 = epc._sample_at(y, fs, [start_s, stop_s])
    clipped = 0

    def samples(k):
        nonlocal clipped
        t_k = (np.asarray(k, dtype=np.float64) + phase) / rate
        m, c = _aperture_means(y, cum, fs, t_k - tau_s, t_k)
        clipped += c
        return m

    tl, tr = (left + phase) / rate, (right + phase) / rate
    pl, pr = samples([left, right])
    area = 0.5 * (p0 + pl) * (tl - start_s) + 0.5 * (pr + p1) * (stop_s - tr)
    if right > left:
        total = 0.5 * (pl + pr)
        for first in range(left + 1, right, _BLOCK):
            k = np.arange(first, min(first + _BLOCK, right), dtype=np.float64)
            total += float(np.sum(samples(k), dtype=np.float64))
        area += total / rate
    if info is not None:
        info["clipped_apertures"] = info.get("clipped_apertures", 0) + clipped
    if not math.isfinite(area):
        raise ValueError("Non-finite partial-aperture integral.")
    return float(area), n_target, "partial"


def full_aperture_error_bound_pct(power, fs, start_s, stop_s, rate_sps, reference_j):
    """100 * 2*D*(Pmax-Pmin)/(T*Pmean) with Pmax/Pmin over all native nodes touching [t0-D, t1+D]."""
    d = 1.0 / float(rate_sps)
    n = len(power)
    i0 = max(0, math.floor((start_s - d) * fs))
    i1 = min(n - 1, math.ceil((stop_s + d) * fs))
    seg = power[i0:i1 + 1]
    return 100.0 * 2.0 * d * (float(np.max(seg)) - float(np.min(seg))) / reference_j


# ---------------------------------------------------------------------------
# per-record computation
# ---------------------------------------------------------------------------
def load_native(record):
    """Native calibrated power exactly as epc.load_scope builds it (same batches, same formula)."""
    path, source, workload = record["path"], record["source"], record["workload"]
    pf = pq.ParquetFile(path)
    n = pf.metadata.num_rows
    native = np.empty(n, dtype=np.float64)
    seen = 0
    for batch in pf.iter_batches(batch_size=epc.CHUNK, columns=["current"], use_threads=False):
        column = batch.column(0)
        if column.null_count:
            raise ValueError("Null values in current.")
        power, _, _, _ = epc.calibrated_power(column.to_numpy(zero_copy_only=False), source, workload)
        native[seen:seen + len(power)] = power
        seen += len(power)
    if seen != n:
        raise ValueError("Incomplete read.")
    return native


def record_name(record):
    return f"{record['workload']}_{record['source']}_{record['run_id']}"


def run_record(record, settings):
    begin = time.monotonic()
    native = load_native(record)
    n = len(native)
    fs = epc.FS_NATIVE
    reduced_len = int(round(n * epc.FS_REDUCED / epc.FS_NATIVE))
    # identical to epc.run_record: common support of native and 1 MS/s branch
    support_stop = min((n - 1) / fs, (reduced_len - 1) / epc.FS_REDUCED)
    cum = cumulative_integral(native)
    phases = np.arange(settings["offsets"], dtype=float) / settings["offsets"]
    models = settings["models"]
    errors = {}       # key "model|duration|rate" -> list
    stats = {"windows": 0, "ineligible_cases": 0, "partial_fallback_full_rates": [],
             "clipped_apertures": {m: 0 for m in models if m != "point"},
             "bound_checks": 0, "bound_violations": [], "max_bound_ratio": 0.0,
             "max_rel_cum_vs_linear_integral": 0.0, "unavailable_durations_s": []}
    for duration in settings["durations"]:
        windows = epc.make_windows(0., support_stop, duration, count=settings["windows"], max_shortfall_s=2e-6)
        if not windows:
            stats["unavailable_durations_s"].append(duration)
        for wi, window in enumerate(windows):
            start, stop = window["start_s"], window["stop_s"]
            ref = epc.linear_window_integral(native, fs, start, stop)
            if ref <= 0 or not math.isfinite(ref):
                raise ValueError("Non-positive reference integral.")
            ref_cum = float(_cum_at(native, cum, fs, [stop])[0] - _cum_at(native, cum, fs, [start])[0])
            stats["max_rel_cum_vs_linear_integral"] = max(stats["max_rel_cum_vs_linear_integral"],
                                                         abs(ref_cum / ref - 1))
            stats["windows"] += 1
            for rate in settings["rates"]:
                if window["actual_duration_s"] * rate + 1e-9 < 3:
                    continue
                bound = full_aperture_error_bound_pct(native, fs, start, stop, rate, ref) if "full" in models else None
                if "partial" in models and not TAU_PARTIAL_S < 1.0 / rate:
                    if rate not in stats["partial_fallback_full_rates"]:
                        stats["partial_fallback_full_rates"].append(rate)
                for phase in phases:
                    try:
                        values = {}
                        if "point" in models:
                            values["point"], _ = epc.sampled_window_energy(native, fs, start, stop, rate,
                                                                           float(phase), "source", 4)
                        if "full" in models:
                            info = {}
                            values["full"], _ = full_aperture_window_energy(native, fs, start, stop, rate,
                                                                            float(phase), 4, cum=cum, info=info)
                            stats["clipped_apertures"]["full"] += info.get("clipped_apertures", 0)
                        if "partial" in models:
                            info = {}
                            values["partial"], _, _ = partial_aperture_window_energy(
                                native, fs, start, stop, rate, float(phase), 4, cum=cum, info=info)
                            stats["clipped_apertures"]["partial"] += info.get("clipped_apertures", 0)
                    except IneligibleWindow:
                        stats["ineligible_cases"] += 1
                        continue
                    for model, e in values.items():
                        errors.setdefault(f"{model}|{duration!r}|{rate}", []).append(100 * (e - ref) / ref)
                    if bound is not None:
                        err = abs(100 * (values["full"] - ref) / ref)
                        stats["bound_checks"] += 1
                        if bound > 0:
                            stats["max_bound_ratio"] = max(stats["max_bound_ratio"], err / bound)
                        if err > bound + 1e-9:
                            stats["bound_violations"].append(dict(duration=duration, window_index=wi, rate=rate,
                                                                  phase=float(phase), error_pct=err, bound_pct=bound))
    per_record_q95 = {}
    for key, vals in errors.items():
        s = epc.summarize_errors(vals)
        per_record_q95[key] = {"q95": s["abs_q95_pct"], "n": s["n_valid"], "max": s["abs_max_pct"]}
    del native, cum
    return {"workload": record["workload"], "source": record["source"], "run_id": record["run_id"],
            "input": epc.file_stamp(record["path"]), "common_support_stop_s": support_stop,
            "per_record": per_record_q95, "stats": stats, "elapsed_s": time.monotonic() - begin,
            "status": "completed"}, errors


def _worker(args):
    record, settings, work = args
    name = record_name(record)
    target = Path(work) / "records" / (name + ".json")
    try:
        before = epc.file_stamp(record["path"])
        result, errors = run_record(record, settings)
        if before != epc.file_stamp(record["path"]):
            raise ValueError("Input changed during evaluation.")
        np.savez_compressed(Path(work) / "records" / (name + ".npz"),
                            **{k: np.asarray(v, dtype=np.float64) for k, v in errors.items()})
        epc.write_json(target, result)
        return name, "completed", result["elapsed_s"]
    except Exception as exc:  # recorded, not hidden
        epc.write_json(target, {"workload": record["workload"], "source": record["source"],
                                "run_id": record["run_id"], "status": "failed", "error": str(exc),
                                "traceback": traceback.format_exc()})
        return name, "failed", str(exc)


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--work", type=Path, required=True, help="Checkpoint directory (records/*.json|npz).")
    p.add_argument("--rates", default=",".join(map(str, epc.FULL_RATES)))
    p.add_argument("--durations", default=",".join(map(repr, epc.FULL_DURATIONS)))
    p.add_argument("--models", default=",".join(MODELS))
    p.add_argument("--windows", type=int, default=16)
    p.add_argument("--offsets", type=int, default=64)
    p.add_argument("--jobs", type=int, default=8)
    args = p.parse_args()
    settings = {"program_version": VERSION, "energy_paper_checks_version": epc.VERSION,
                "energy_paper_checks_md5": hashlib.md5(Path(epc.__file__).read_bytes()).hexdigest(),
                "rates": [int(x) for x in args.rates.split(",")],
                "durations": [float(x) for x in args.durations.split(",")],
                "models": [m for m in args.models.split(",") if m],
                "windows": args.windows, "offsets": args.offsets, "endpoint_mode": "source",
                "min_samples": 4, "tau_partial_s": TAU_PARTIAL_S, "quantile_method": "linear",
                "support_convention": "apertures clipped to measured source support; counted",
                "data_root": str(args.data_root.resolve())}
    assert all(m in MODELS for m in settings["models"])
    args.work.mkdir(parents=True, exist_ok=True)
    (args.work / "records").mkdir(exist_ok=True)
    sfile = args.work / "settings.json"
    if sfile.exists():
        if json.loads(sfile.read_text()) != json.loads(json.dumps(settings)):
            raise SystemExit("Work directory belongs to different settings.")
    else:
        epc.write_json(sfile, settings)
    records, problems, inventory = epc.discover_scopes(args.data_root.resolve(), list(epc.WORKLOADS))
    epc.write_json(args.work / "input_inventory.json", {"records": records, "problems": problems,
                                                        "inventory": inventory})
    epc.log(f"{len(records)} records, {len(problems)} problems")
    for prob in problems:
        epc.log("PROBLEM: " + prob)
    todo = []
    for record in records:
        target = args.work / "records" / (record_name(record) + ".json")
        saved = epc.read_small_json(target, limit=50_000_000)
        if saved and saved.get("status") == "completed" and saved.get("input") == epc.file_stamp(record["path"]) \
                and (args.work / "records" / (record_name(record) + ".npz")).exists():
            continue
        todo.append(record)
    epc.log(f"{len(records) - len(todo)} records already done, {len(todo)} to compute with {args.jobs} jobs")
    begin = time.time()
    with mp.get_context("fork").Pool(args.jobs, maxtasksperchild=4) as pool:
        for i, (name, status, info) in enumerate(pool.imap_unordered(
                _worker, [(r, settings, str(args.work)) for r in todo]), 1):
            epc.log(f"[{i}/{len(todo)}] {name}: {status} {info}")
    epc.write_json(args.work / "run_timing.json", {"started_unix": begin, "finished_unix": time.time(),
                                                   "wall_s": time.time() - begin, "computed": len(todo)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
