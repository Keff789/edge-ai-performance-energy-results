# Averaging sensor models (reviewer sensitivity)

Two averaging sensor models evaluated on exactly the recordings, windows, rates and grid offsets of the native point-sampling reconstruction in [`../scopes/`](../scopes/): 6 workloads, 59 executions, 118 PicoScope/Tektronix traces at 5 MS/s, 9 window lengths, 19 rates (50–160000 S/s), up to 16 windows, 64 offsets, `min_samples=4`, `source` endpoints, `linear` quantiles.

| model | sample k | integration |
|---|---|---|
| `point` | instantaneous interpolated power at t_k (unchanged `sampled_window_energy`, v1.0.1) | trapezoid |
| `partial` | mean over [t_k − 140 µs, t_k]; if 140 µs ≥ 1/rate (≥ 9400 S/s) the `full` model is used, flagged as `partial_uses_full_aperture` | trapezoid, `source` endpoints |
| `full` | mean over [t_k − 1/rate, t_k] (integrate-and-dump) | Σ S_k · \|[t_k − 1/rate, t_k] ∩ [t0, t1]\| |

Aperture means are exact integrals of the native piecewise-linear interpolant (float64 prefix sum). Errors use the native `linear_window_integral` reference. Hierarchy: Q95 per recording over windows × offsets, Q95 over recordings per workload × source, envelope = maximum over the 12 groups.

## Checks

- Step 0: point sampling at 2 kS/s reproduces 11.23 / 3.96 / 1.19 / 0.43 % for 0.02 / 0.1 / 1 / 10 s ([logs/step0_check.txt](logs/step0_check.txt)); in the full run, the `point` envelope equals all 168 cells of [`../scopes/scope_envelope.csv`](../scopes/scope_envelope.csv) with zero difference ([logs/report.log](logs/report.log)).
- Inputs are identical in size and mtime to the published native run (`run_manifest.json`).
- Unit tests ([logs/unit_tests.log](logs/unit_tests.log)): constant power exact for all models; full-aperture bound 2·Δ·(Pmax−Pmin)/(T·Pmean) checked on every evaluated case: 18,026,742 cases, 0 violations, max error/bound 0.14 ([averaging_qa.json](averaging_qa.json)).

## Caveats

- Support convention: an aperture reaching beyond the measured trace is clipped to the trace (no extrapolation). For windows touching the start or end of a trace this makes the boundary term of `full` exact. The single 10-s window spans the full trace, so `full` at 10 s is ≈ 0 by construction and must not be read as a sensor result. For shorter durations 2 of 16 windows are affected. [`interior_windows/`](interior_windows/) repeats the aggregation without these cases: at 2 kS/s the envelope changes by at most 0.08 pp (up to 2.2 pp at ≤ 400 S/s, where errors exceed 15 %), and 10 s drops out.
- 20 ms at 150 S/s: only offsets whose grid hits both window edges have 4 samples (same eligibility as point sampling); `full` is then exact (0 %). The stable minimum rate criterion is unaffected.

## Files

`averaging_groups.csv`, `averaging_envelope.csv`, `averaging_numbers.tex`, `averaging_vs_point.pdf` (LaTeX inputs), `run_manifest.json`, `run_settings.json`, `record_audit.jsonl` (per-trace Q95 per model/duration/rate and QA counters), `averaging_qa.json`, `logs/`. Per-case raw errors (≈ 410 MB NPZ) are not bundled. Paths are written relative to the external `external-measurements` root as in `../scopes/`.

Programs: [`energy_averaging_models.py`](../../../../../scripts/energy-measurement/raw-analysis/energy_averaging_models.py) (imports `energy_paper_checks.py` v1.0.1 unchanged), [`energy_averaging_report.py`](../../../../../scripts/energy-measurement/raw-analysis/energy_averaging_report.py), [`plot_averaging_vs_point.py`](../../../../../scripts/energy-measurement/raw-analysis/plot_averaging_vs_point.py), [`test_energy_averaging_models.py`](../../../../../scripts/energy-measurement/raw-analysis/test_energy_averaging_models.py).
