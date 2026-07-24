"""Novelty detection on synthetic time series with and without decay."""
import numpy as np
import pandas as pd

from stats_engine import novelty


def _timeseries(effect_by_day, seed=0):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2026-06-01", periods=len(effect_by_day), freq="D")
    rows = []
    for d, eff in zip(dates, effect_by_day):
        base = 0.10 + rng.normal(0, 0.002)
        rows.append({"event_date": d, "variant": "control", "conversion_rate": base})
        rows.append(
            {"event_date": d, "variant": "treatment", "conversion_rate": base + eff}
        )
    return pd.DataFrame(rows)


def test_detects_decaying_effect():
    # Effect starts high (~0.05) and decays to ~0.01 -> novelty present.
    days = np.arange(21)
    effect = 0.01 + 0.04 * np.exp(-days / 4.0)
    ts = _timeseries(effect)
    res = novelty.analyze(ts, metric="conversion_rate")
    assert res.is_novelty_present
    assert res.early_effect > res.stabilised_effect
    assert res.decay_ratio > 1.3


def test_stable_effect_not_flagged():
    days = np.arange(21)
    effect = np.full_like(days, 0.02, dtype=float)
    ts = _timeseries(effect)
    res = novelty.analyze(ts, metric="conversion_rate")
    assert not res.is_novelty_present
