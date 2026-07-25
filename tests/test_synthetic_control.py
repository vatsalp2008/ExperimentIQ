"""Synthetic control: recovers a known effect, and beats DiD when pre-trends
diverge (its whole reason to exist)."""
import numpy as np

from stats_engine.causal import synthetic_control as sc


def _random_walk(rng, T, drift=0.0):
    return np.cumsum(rng.normal(drift, 1.0, T)) + 50


def test_recovers_known_effect_and_weights():
    rng = np.random.default_rng(0)
    T, start, J = 40, 28, 5
    donors = np.column_stack([_random_walk(rng, T, drift=d) for d in (0.1, -0.05, 0.2, 0.0, 0.15)])
    # Treated is a convex combo of donors 1 and 3, plus small noise.
    true_w = np.array([0.0, 0.6, 0.0, 0.4, 0.0])
    treated = donors @ true_w + rng.normal(0, 0.3, T)
    effect = 6.0
    treated[start:] += effect

    res = sc.fit(treated, donors, treatment_start=start)
    assert res.pre_rmse < 1.0                     # synthetic tracks pre-period well
    assert abs(res.att - effect) < 1.0            # recovers the injected effect
    assert res.weights[1] + res.weights[3] > 0.8  # weight concentrates on true donors
    assert abs(sum(res.weights) - 1.0) < 1e-6     # convex combination


def test_beats_did_under_divergent_trends():
    rng = np.random.default_rng(1)
    T, start = 40, 28
    t = np.arange(T)
    # Treated tracks a STEEP-trend donor; other donors are flat. A DiD that uses
    # the average donor as control is biased by the trend mismatch.
    steep = 0.8 * t + rng.normal(0, 0.3, T) + 20
    flat1 = 0.05 * t + rng.normal(0, 0.3, T) + 40
    flat2 = -0.02 * t + rng.normal(0, 0.3, T) + 45
    donors = np.column_stack([steep, flat1, flat2])
    effect = 5.0
    treated = steep.copy() + rng.normal(0, 0.3, T)
    treated[start:] += effect

    res = sc.fit(treated, donors, treatment_start=start)

    # Naive DiD using the simple average of donors as the control.
    avg = donors.mean(axis=1)
    did = (treated[start:].mean() - treated[:start].mean()) - (avg[start:].mean() - avg[:start].mean())

    sc_err = abs(res.att - effect)
    did_err = abs(did - effect)
    assert sc_err < did_err          # SC is closer to the truth...
    assert sc_err < 1.0              # ...and close in absolute terms
    assert res.weights[0] > 0.8      # it leans on the trend-matched donor
