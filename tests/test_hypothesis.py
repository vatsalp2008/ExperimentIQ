"""Hypothesis tests validated against scipy directly."""
import numpy as np
from scipy import stats

from stats_engine import hypothesis


def test_welch_matches_scipy():
    rng = np.random.default_rng(0)
    control = rng.normal(10, 3, 500)
    treatment = rng.normal(11, 4, 480)

    res = hypothesis.t_test(control, treatment)
    ref = stats.ttest_ind(treatment, control, equal_var=False)

    assert res.statistic == np.float64(ref.statistic).item() or abs(
        res.statistic - ref.statistic
    ) < 1e-9
    assert abs(res.p_value - ref.pvalue) < 1e-12
    # Positive estimate because treatment mean > control mean.
    assert res.estimate > 0
    # CI should bracket the true difference (1.0) with high probability.
    assert res.ci_lower < 1.0 < res.ci_upper


def test_welch_no_effect_not_significant():
    rng = np.random.default_rng(1)
    a = rng.normal(0, 1, 2000)
    b = rng.normal(0, 1, 2000)
    res = hypothesis.t_test(a, b)
    assert not res.significant


def test_mann_whitney_matches_scipy_and_direction():
    rng = np.random.default_rng(2)
    control = rng.exponential(1.0, 300)
    treatment = rng.exponential(1.4, 300)  # stochastically larger

    res = hypothesis.mann_whitney(control, treatment)
    ref = stats.mannwhitneyu(treatment, control, alternative="two-sided")
    assert abs(res.statistic - ref.statistic) < 1e-9
    assert abs(res.p_value - ref.pvalue) < 1e-12
    assert res.effect_size > 0  # treatment stochastically larger


def test_delta_method_ratio_recovers_true_ratio_difference():
    rng = np.random.default_rng(3)
    n = 5000
    # Control CTR ~ 0.10, treatment ~ 0.12 (per-user clicks/pageviews).
    c_pv = rng.integers(1, 20, n)
    c_clicks = rng.binomial(c_pv, 0.10)
    t_pv = rng.integers(1, 20, n)
    t_clicks = rng.binomial(t_pv, 0.12)

    res = hypothesis.delta_method_ratio(c_clicks, c_pv, t_clicks, t_pv)
    # True difference in ratios is ~0.02 and should be detected.
    assert res.estimate > 0
    assert res.significant
    assert res.ci_lower < 0.02 < res.ci_upper


def test_delta_method_no_effect_calibrated():
    """Under the null, the delta-method p-value should exceed 0.05 most of the time."""
    false_positives = 0
    trials = 40
    for seed in range(trials):
        rng = np.random.default_rng(100 + seed)
        n = 2000
        c_pv = rng.integers(1, 20, n)
        c_clicks = rng.binomial(c_pv, 0.10)
        t_pv = rng.integers(1, 20, n)
        t_clicks = rng.binomial(t_pv, 0.10)  # same rate
        res = hypothesis.delta_method_ratio(c_clicks, c_pv, t_clicks, t_pv)
        if res.p_value < 0.05:
            false_positives += 1
    # ~5% expected; allow slack for the small number of trials.
    assert false_positives <= 6
