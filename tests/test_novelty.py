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
    assert res.p_value < 0.05
    # It is still fading after 3 weeks, so 3 weeks is not enough.
    assert res.recommended_min_duration_days > 21


def test_only_an_improvement_can_fade():
    """Load times: a drop is the good news, and it is what has to last."""
    fading = 0.01 + 0.04 * np.exp(-np.arange(21) / 4.0)
    faster, slower = _timeseries(-fading), _timeseries(fading)
    res = novelty.analyze(faster, metric="conversion_rate", lower_is_better=True)
    assert res.is_novelty_present and res.decay_ratio > 1.3
    assert res.early_effect < res.stabilised_effect < 0        # reported as it is
    assert novelty.analyze(faster, metric="conversion_rate").status == "none"
    assert novelty.analyze(slower, metric="conversion_rate", lower_is_better=True).status == "none"


def test_lower_is_better_is_the_same_check_upside_down():
    for seed in range(60):
        effect = _noisy_effects(np.full(21, 0.004), sd=0.007, seed=seed)
        mirrored = effect.assign(conversion_rate=-effect.conversion_rate)
        res, other = novelty.analyze(effect), novelty.analyze(mirrored, lower_is_better=True)
        assert (other.status, other.p_value) == (res.status, res.p_value)
        assert other.effect_by_week == [-e for e in res.effect_by_week]


def test_stable_effect_not_flagged():
    days = np.arange(21)
    effect = np.full_like(days, 0.02, dtype=float)
    ts = _timeseries(effect)
    res = novelty.analyze(ts, metric="conversion_rate")
    assert not res.is_novelty_present


def _noisy_effects(effect_by_day, sd, seed):
    """Like the real data: the daily effect carries sampling noise of its own."""
    rng = np.random.default_rng(seed)
    return _timeseries(effect_by_day + rng.normal(0, sd, len(effect_by_day)), seed)


def test_noise_alone_is_rarely_called_novelty():
    """Regression: with a CONSTANT effect the size rule alone fired ~35% of the time."""
    runs = [
        novelty.analyze(_noisy_effects(np.full(21, 0.004), sd=0.007, seed=s))
        for s in range(400)
    ]
    size_rule_only = np.mean([r.status != "none" for r in runs])
    called_present = np.mean([r.is_novelty_present for r in runs])
    assert size_rule_only > 0.25      # the noise really is big enough to fool it
    assert called_present < 0.08      # nominal 5%


def test_inconclusive_drop_is_possible_not_present():
    days = np.arange(21)
    ts = _noisy_effects(0.004 * (1 + np.exp(-days / 4.5)), sd=0.007, seed=3)
    res = novelty.analyze(ts)
    if res.status != "none":
        assert res.status == "possible"
        assert not res.is_novelty_present


def test_effect_that_disappears_is_caught():
    # Early lift, then nothing at all: there is no ratio to compute, but this is
    # the clearest novelty effect there is.
    effect = np.where(np.arange(21) < 7, 0.03, -0.002)
    res = novelty.analyze(_noisy_effects(effect, sd=0.001, seed=0))
    assert res.is_novelty_present
    assert res.decay_ratio is None
