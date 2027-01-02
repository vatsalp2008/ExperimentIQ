"""Hypothesis tests validated against scipy, against a bootstrap, and by how often they
find an effect that isn't there."""
import numpy as np
import pytest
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


# --- Percentiles of something users do many times ----------------------------
def _page_loads(rng, n_users, slower=1.0):
    """Load times and whose they are. Everybody has a usual speed, so one user's page
    loads resemble each other."""
    pages = 1 + rng.poisson(20, n_users)
    users = np.repeat(np.arange(n_users), pages)
    usual = 1000 * slower * rng.lognormal(0, 0.35, n_users)
    return usual[users] * rng.lognormal(0, 0.45, len(users)), users


@pytest.mark.parametrize("quantile", [0.5, 0.95])
def test_quantile_test_finds_nothing_where_there_is_nothing(quantile):
    """5% false alarms. A test that takes every page load for independent evidence gives
    at least five times as many."""
    rng, runs = np.random.default_rng(9), 600
    false_alarms = naive_false_alarms = 0
    for _ in range(runs):
        arms = [_page_loads(rng, 400) for _ in range(2)]
        false_alarms += hypothesis.quantile_test(*arms, quantile).significant
        each_on_its_own = [(values, np.arange(len(values))) for values, _ in arms]
        naive_false_alarms += hypothesis.quantile_test(*each_on_its_own, quantile).significant
    assert 0.03 < false_alarms / runs < 0.075
    assert naive_false_alarms / runs > 0.25


@pytest.mark.parametrize("quantile", [0.5, 0.95])
def test_quantile_test_agrees_with_a_bootstrap_over_users(quantile):
    rng = np.random.default_rng(6)
    arms = [_page_loads(rng, 1_500), _page_loads(rng, 1_500, slower=1.1)]
    res = hypothesis.quantile_test(*arms, quantile)
    assert res.estimate == pytest.approx(
        np.quantile(arms[1][0], quantile) - np.quantile(arms[0][0], quantile)
    )
    assert res.significant and res.estimate > 0
    assert res.ci_upper - res.ci_lower == pytest.approx(2 * 1.96 * res.std_err, rel=1e-3)

    variance = 0.0
    for values, users in arms:
        of_user = np.split(values, np.flatnonzero(np.diff(users)) + 1)
        # Somebody whose pages are slow pulls the percentile up.
        pull = hypothesis.linearize_quantile(values, users, quantile)
        assert np.corrcoef(pull, [np.mean(v) for v in of_user])[0, 1] > 0.5
        resampled = [
            np.quantile(np.concatenate([of_user[i] for i in rng.integers(0, 1_500, 1_500)]), quantile)
            for _ in range(400)
        ]
        variance += np.var(resampled, ddof=1)
    assert res.std_err == pytest.approx(np.sqrt(variance), rel=0.15)


@pytest.mark.parametrize("values, users, why", [
    ([], [], "no values"),
    ([800.0, 900.0, 1000.0], [0, 0, 0], "one user"),
    ([800.0, 900.0, 1000.0, 1100.0], [4, 4, 4, 4], "one user"),     # the others have none
    ([800.0, 900.0, 1000.0], [0, 1, 2], "too few values"),        # the p95 would be a guess
])
def test_quantile_test_refuses_too_few_values(values, users, why):
    enough = _page_loads(np.random.default_rng(7), 400)
    few = np.array(values), np.array(users, dtype=int)
    for arms in ((few, enough), (enough, few)):
        with pytest.raises(ValueError, match=why):
            hypothesis.quantile_test(*arms, 0.95)
