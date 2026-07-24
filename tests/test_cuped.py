"""CUPED: unbiased mean, variance reduction ~= rho^2, no-op when uncorrelated."""
import numpy as np

from stats_engine import cuped, hypothesis


def _make_correlated(rng, n, rho, effect=0.0):
    """Return (metric, covariate) with target correlation rho and a mean shift."""
    x = rng.normal(0, 1, n)
    noise = rng.normal(0, 1, n)
    y = rho * x + np.sqrt(1 - rho ** 2) * noise + effect
    return y, x


def test_variance_reduction_matches_rho_squared():
    rng = np.random.default_rng(0)
    rho = 0.7
    yc, xc = _make_correlated(rng, 20000, rho)
    yt, xt = _make_correlated(rng, 20000, rho)
    res = cuped.apply(yc, xc, yt, xt)
    # Reduction should be close to rho^2 (49%).
    assert abs(res.variance_reduction_pct / 100 - rho ** 2) < 0.03


def test_cuped_preserves_treatment_effect():
    rng = np.random.default_rng(1)
    rho = 0.6
    true_effect = 0.3
    yc, xc = _make_correlated(rng, 30000, rho, effect=0.0)
    yt, xt = _make_correlated(rng, 30000, rho, effect=true_effect)

    raw = hypothesis.t_test(yc, yt)
    res = cuped.apply(yc, xc, yt, xt)
    adj = hypothesis.t_test(res.adjusted_control, res.adjusted_treatment)

    # Point estimate essentially unchanged (unbiased)...
    assert abs(adj.estimate - true_effect) < 0.03
    assert abs(raw.estimate - adj.estimate) < 0.03
    # ...but the CI is tighter (variance reduced).
    raw_width = raw.ci_upper - raw.ci_lower
    adj_width = adj.ci_upper - adj.ci_lower
    assert adj_width < raw_width


def test_cuped_noop_when_uncorrelated():
    rng = np.random.default_rng(2)
    yc = rng.normal(0, 1, 5000)
    xc = rng.normal(0, 1, 5000)  # independent of yc
    yt = rng.normal(0, 1, 5000)
    xt = rng.normal(0, 1, 5000)
    res = cuped.apply(yc, xc, yt, xt)
    # Near-zero correlation -> near-zero reduction (can be slightly negative).
    assert res.variance_reduction_pct < 2.0
