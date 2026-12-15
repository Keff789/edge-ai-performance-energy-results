#!/usr/bin/env python3
"""Plausibility tests for the averaging sensor models (run directly or with pytest)."""
from __future__ import annotations

import math
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import energy_averaging_models as am  # noqa: E402
import energy_paper_checks as epc  # noqa: E402
import numpy as np  # noqa: E402

FS = 100_000.0
REAL_RECORD = Path(os.environ.get("AVG_TEST_REAL_PARQUET",
                   "/homes/jwachsmuth/power_measurements/tek_scope_comparison/yoloint8/5000000/tek_hsi_0.parquet"))


def _all_models(y, fs, t0, t1, rate, phase, cum=None):
    p, n = epc.sampled_window_energy(y, fs, t0, t1, rate, phase, "source", 4)
    f, nf = am.full_aperture_window_energy(y, fs, t0, t1, rate, phase, 4, cum=cum)
    q, nq, used = am.partial_aperture_window_energy(y, fs, t0, t1, rate, phase, 4, cum=cum)
    assert n == nf == nq
    return p, f, q, used


def test_constant_signal_exact_all_models():
    y = np.full(200_001, 23.75)
    for rate in (50, 2000, 9400, 100000):
        for phase in (0.0, 0.37, 63 / 64):
            for t0, t1 in ((0.0, 0.5), (0.0123456, 1.9876543), (0.3, 2.0)):
                if (t1 - t0) * rate < 4:
                    continue
                ref = epc.linear_window_integral(y, FS, t0, t1)
                for e in _all_models(y, FS, t0, t1, rate, phase)[:3]:
                    assert abs(e / ref - 1) < 1e-12, (rate, phase, t0, t1, e, ref)


def test_cumulative_integral_matches_linear_window_integral():
    rng = np.random.default_rng(1)
    y = 20 + rng.standard_normal(500_003)
    cum = am.cumulative_integral(y, block=65_536)
    for t0, t1 in ((0.0, 5.0), (0.123457, 3.3), (1.000001, 1.000013), (4.2, 5.00002)):
        a = epc.linear_window_integral(y, FS, t0, t1)
        b = float(am._cum_at(y, cum, FS, [t1])[0] - am._cum_at(y, cum, FS, [t0])[0])
        assert abs(b - a) <= 1e-10 * abs(a), (t0, t1, a, b)


def test_full_aperture_equals_telescoped_form():
    """sum_k S_k*overlap_k == exact integral over [t_a,t_b] + two boundary rectangles."""
    rng = np.random.default_rng(2)
    y = 15 + np.cumsum(rng.standard_normal(400_001)) * 0.01
    cum = am.cumulative_integral(y)
    for rate, phase, t0, t1 in ((2000, 0.3, 0.10001, 3.2), (85, 0.0, 0.0, 2.5), (80000, 0.9, 1.0, 1.01)):
        e, _ = am.full_aperture_window_energy(y, FS, t0, t1, rate, phase, cum=cum)
        u0, u1 = t0 * rate - phase, t1 * rate - phase
        a, b = math.ceil(u0), math.floor(u1)
        ta, tb, d = (a + phase) / rate, (b + phase) / rate, 1 / rate
        mean = lambda lo, hi: epc.linear_window_integral(y, FS, max(lo, 0), hi) / (hi - max(lo, 0))
        tel = epc.linear_window_integral(y, FS, ta, tb)
        tel += mean(ta - d, ta) * (ta - t0) if ta > t0 else 0.0
        tel += mean(tb, tb + d) * (t1 - tb) if t1 > tb else 0.0
        assert abs(e / tel - 1) < 1e-10, (rate, e, tel)


def test_partial_small_tau_converges_to_point():
    rng = np.random.default_rng(3)
    y = 20 + rng.standard_normal(300_001)
    p, _ = epc.sampled_window_energy(y, FS, 0.2, 2.7, 2000, 0.41)
    q, _, used = am.partial_aperture_window_energy(y, FS, 0.2, 2.7, 2000, 0.41, tau_s=1e-9)
    assert used == "partial" and abs(q / p - 1) < 1e-7


def test_partial_falls_back_to_full_when_tau_not_below_period():
    y = 20 + np.sin(np.arange(300_001) / 37.0)
    for rate in (9400, 16000, 100000):  # 1/rate <= 140 us
        f, _ = am.full_aperture_window_energy(y, FS, 0.2, 1.7, rate, 0.25)
        q, _, used = am.partial_aperture_window_energy(y, FS, 0.2, 1.7, rate, 0.25)
        assert used == "full" and q == f
    _, _, used = am.partial_aperture_window_energy(y, FS, 0.2, 1.7, 5500, 0.25)
    assert used == "partial"


def test_ineligible_same_as_point():
    y = np.full(100_001, 5.0)
    for fn in (lambda: epc.sampled_window_energy(y, FS, 0.1, 0.1012, 2000, 0.0),
               lambda: am.full_aperture_window_energy(y, FS, 0.1, 0.1012, 2000, 0.0),
               lambda: am.partial_aperture_window_energy(y, FS, 0.1, 0.1012, 2000, 0.0)):
        try:
            fn()
        except epc.IneligibleWindow:
            continue
        raise AssertionError("expected IneligibleWindow")


def _check_bound(y, fs, windows, rates, phases):
    cum = am.cumulative_integral(y)
    worst, violations, n = 0.0, [], 0
    for t0, t1 in windows:
        ref = epc.linear_window_integral(y, fs, t0, t1)
        for rate in rates:
            if (t1 - t0) * rate < 4:
                continue
            bound = am.full_aperture_error_bound_pct(y, fs, t0, t1, rate, ref)
            for phase in phases:
                e, _ = am.full_aperture_window_energy(y, fs, t0, t1, rate, phase, cum=cum)
                err = abs(100 * (e - ref) / ref)
                n += 1
                worst = max(worst, err / bound if bound else 0)
                if err > bound + 1e-9:
                    violations.append((t0, t1, rate, phase, err, bound))
    return n, worst, violations


def test_full_aperture_bound_synthetic():
    rng = np.random.default_rng(4)
    y = 10 + 8 * (rng.random(500_001) > 0.5)  # worst-case two-level switching
    n, worst, viol = _check_bound(y, FS, [(0.0, 0.02), (0.0371, 0.1371), (1.0, 2.0), (0.0, 5.0)],
                                  [50, 400, 2000, 9400, 45000], np.arange(16) / 16)
    assert n > 0 and not viol, viol[:5]


def test_full_aperture_bound_real_windows():
    """A few real windows from one yoloint8/tek recording (dominant group); skipped without data."""
    if not REAL_RECORD.is_file():
        print("SKIP real-data bound test: no input")
        return
    y = am.load_native({"path": REAL_RECORD, "source": "tek", "workload": "yoloint8"})
    support = 9.999999
    wins = []
    for d in (0.02, 0.1, 1.0, 10.0):
        wins += [(w["start_s"], w["stop_s"]) for w in epc.make_windows(0., support, d, count=4)]
    n, worst, viol = _check_bound(y, epc.FS_NATIVE, wins, [50, 2000, 16000, 160000], np.arange(8) / 8)
    print(f"real-data bound check: {n} cases, max error/bound = {worst:.3f}, violations = {len(viol)}")
    assert not viol, viol[:5]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
