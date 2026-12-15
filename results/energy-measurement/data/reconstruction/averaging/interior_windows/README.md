# Averaging models without clipped apertures (interior windows)

Re-aggregation of the stored per-case errors of the main averaging run (`../`), without any new computation on the traces. A case (window, rate, offset) is excluded if any full-aperture interval [t_k − 1/rate, t_k] reaches outside the measured trace [0, (n−1)/fs]. A clipped 140-µs partial aperture implies a clipped full aperture, so the same case set is used for `point`, `partial` and `full` (paired comparison).

Result of the criterion ([interior_qa.json](interior_qa.json)): exactly the first and last of the 16 windows are excluded for every duration from 20 ms to 5 s, at every rate and offset; the single 10-s window spans the whole trace and is excluded, so **10 s has no value here**. 15,674,176 of 18,026,742 cases remain.

Checks (the program aborts otherwise): the rebuilt case order matches the stored array length for every key; the geometric count of clipped apertures equals the count of the main run (full 2,492,750, partial 1,216,580); the all-case per-trace Q95 of the main run is reproduced exactly.

Envelope Q95 at 2 kS/s (all cases → interior cases):

| T | point | partial 140 µs | full |
|---|---|---|---|
| 20 ms | 11.23 → 11.23 % | 5.42 → 5.43 % | 0.34 → 0.35 % |
| 100 ms | 3.96 → 3.98 % | 1.58 → 1.66 % | 0.07 → 0.07 % |
| 1 s | 1.19 → 1.22 % | 0.55 → 0.56 % | 0.007 → 0.007 % |
| 5 s | 0.56 → 0.57 % | 0.17 → 0.18 % | 0.001 → 0.001 % |
| 10 s | 0.43 → — | 0.13 → — | ≈ 0 → — |

Excluding the edge windows changes the 2-kS/s envelope by at most 0.08 pp; over all rates the largest change is 2.2 pp (partial, 50 ms, 400 S/s: 17.70 → 19.86 %), only at rates where the error is far above 1 %. The small `full` errors at 20 ms to 5 s are therefore not a clipping artefact: integrate-and-dump telescopes to the exact integral plus two boundary terms. Only the 10-s `full` value of the main run is an artefact. Stable minimum rate for `full` (< 1 %) is unchanged: 150 S/s at 100 ms, 1.2 kS/s at 20 ms.

Macros in `averaging_numbers.tex` carry the prefix `AvgInt` so they can be loaded next to `../averaging_numbers.tex`. The published point-sampling results (`../../scopes/`) remain the all-window evaluation.

Program: [`energy_averaging_interior.py`](../../../../../../scripts/energy-measurement/raw-analysis/energy_averaging_interior.py); plot: `plot_averaging_vs_point.py` with this folder as argument.
