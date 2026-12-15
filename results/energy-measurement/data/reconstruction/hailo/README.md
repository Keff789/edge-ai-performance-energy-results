# Hailo-10 point-sampling reconstruction

The native point-sampling reconstruction of [`../scopes/`](../scopes/) (Jetson) applied to the Hailo-10 5-MS/s traces: `hailo_sweep/{gemm,yolo}/5000000Sps/{0..14}`, 15 executions per workload, PicoScope only (whole M.2 card input, host excluded). Same program and parameters as the Jetson branch (`energy_paper_checks.py` v1.0.1, imported unchanged): 9 window lengths (20 ms – 10 s), 19 rates (50–160000 S/s), up to 16 windows, 64 offsets, `sampled_window_energy` with `source` endpoints and `min_samples=4`, error against `linear_window_integral` on the native trace. Hierarchy: Q95 per execution over windows × offsets, Q95 over the 15 executions per workload (`linear`), envelope = maximum over the two workloads.

Envelope Q95 at 2 kS/s and persistent minimum rates (a rate passes if it and every higher tested rate have envelope ≤ limit; no envelope cell equals a limit exactly, so `<` and `≤` agree):

| T (s) | GEMM | YOLO | Hailo-10 envelope | Jetson envelope | Hailo-10 persistent 1 % | Hailo-10 persistent 0.5 % |
|---|---|---|---|---|---|---|
| 0.02 | 2.51 % | 4.22 % | 4.22 % | 11.23 % | 25 kS/s | 100 kS/s |
| 0.05 | 1.58 % | 2.55 % | 2.55 % | 6.05 % | 9.4 kS/s | 45 kS/s |
| 0.1 | 1.13 % | 1.86 % | 1.86 % | 3.96 % | 5.5 kS/s | 25 kS/s |
| 0.2 | 0.86 % | 1.47 % | 1.47 % | 2.70 % | 3.3 kS/s | 9.4 kS/s |
| 0.5 | 0.64 % | 1.07 % | 1.07 % | 1.68 % | 2.5 kS/s | 5.5 kS/s |
| 1 | 0.55 % | 0.88 % | 0.88 % | 1.19 % | 2 kS/s | 2.5 kS/s |
| 2 | 0.45 % | 0.77 % | 0.77 % | 0.85 % | 2 kS/s | 2.5 kS/s |
| 5 | 0.25 % | 0.60 % | 0.60 % | 0.56 % | 2 kS/s | 2.5 kS/s |
| 10 | 0.15 % | 0.31 % | 0.31 % | 0.43 % | 1.2 kS/s | 2 kS/s |

Jetson persistent 1 % minima for comparison (same rule, [`../scopes/scope_envelope.csv`](../scopes/scope_envelope.csv)): 16 kS/s at 0.5–2 s, 1.2 kS/s at 5 s, 680 S/s at 10 s. Figure: [`hailo_vs_jetson_2ksps.pdf`](hailo_vs_jetson_2ksps.pdf).

## Checks

- All 30 executions completed; the linear integral over the YAML `start_stop_idx` interval equals the YAML energy within 2·10⁻¹⁰ % for every execution; all durations are `matches_legacy_N_over_fs` ([`hailo_summary.json`](hailo_summary.json)).
- Re-aggregating the stored per-execution checkpoints with the archived program reproduces the CSVs of the original run byte for byte ([`logs/aggregate.log`](logs/aggregate.log)).

## Limits of comparability

- One measurement path: only the PicoScope exists, so the envelope covers 2 groups instead of 12 and no Tektronix cross-check is possible.
- Stored power in W is used without recalibration (as in the Hailo PSD branch); no separate PicoScope calibration of the M.2 path is documented. A pure gain error cancels in relative errors, an offset would not.
- Windows lie inside the active execution interval (≈ 102 s for GEMM, ≈ 103 s for YOLO), whereas the Jetson windows span the whole 10-s recording.
- Point sampling only; the averaging models of [`../averaging/`](../averaging/) were not run on Hailo.

## Files

`hailo_envelope.csv`, `hailo_groups.csv`, `hailo_persistent_minima.csv`, `hailo_record_audit.jsonl` (per-execution Q95/max/n per duration × rate, input stamps relative to `external-measurements`), `hailo_summary.json`, `hailo_vs_jetson_2ksps.pdf`, `logs/` (run log, timing: 1307 s wall with 15 jobs). Raw traces (≈ 4.6 GB each) are not bundled.

Programs: [`hailo_point_reconstruction.py`](../../../../../scripts/energy-measurement/raw-analysis/hailo_point_reconstruction.py), [`plot_hailo_vs_jetson.py`](../../../../../scripts/energy-measurement/raw-analysis/plot_hailo_vs_jetson.py).
