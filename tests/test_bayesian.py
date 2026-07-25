"""Bayesian Beta-Binomial model validated against a numerical-integration oracle."""
import numpy as np
from scipy import integrate, stats

from stats_engine import bayesian


def _exact_prob_treatment_better(a_t, b_t, a_c, b_c):
    """Exact P(p_T > p_C) = ∫ f_T(x) F_C(x) dx, by quadrature (independent oracle)."""
    f = lambda x: stats.beta.pdf(x, a_t, b_t) * stats.beta.cdf(x, a_c, b_c)
    val, _ = integrate.quad(f, 0, 1)
    return val


def test_prob_better_matches_numerical_integration():
    cs, cn, ts, tn = 100, 1000, 130, 1000  # treatment clearly better
    res = bayesian.beta_binomial(cs, cn, ts, tn)
    exact = _exact_prob_treatment_better(1 + ts, 1 + tn - ts, 1 + cs, 1 + cn - cs)
    assert abs(res.prob_treatment_better - exact) < 0.005
    assert res.prob_treatment_better > 0.97


def test_equal_data_is_a_coin_flip():
    res = bayesian.beta_binomial(120, 1000, 120, 1000)
    assert abs(res.prob_treatment_better - 0.5) < 0.02


def test_posterior_means_are_analytic():
    res = bayesian.beta_binomial(50, 500, 75, 500)
    assert abs(res.expected_control_rate - (1 + 50) / (2 + 500)) < 1e-12
    assert abs(res.expected_treatment_rate - (1 + 75) / (2 + 500)) < 1e-12
    assert res.expected_absolute_lift > 0


def test_expected_loss_favours_the_better_arm():
    res = bayesian.beta_binomial(100, 2000, 160, 2000)  # treatment better
    assert res.expected_loss_treatment >= 0
    assert res.expected_loss_control >= 0
    # Shipping the winning arm (treatment) risks little; shipping control risks more.
    assert res.expected_loss_treatment < res.expected_loss_control
    assert res.expected_loss_treatment < 1e-3


def test_symmetry_when_arms_swapped():
    a = bayesian.beta_binomial(100, 1000, 140, 1000)
    b = bayesian.beta_binomial(140, 1000, 100, 1000)  # arms swapped
    assert abs(a.prob_treatment_better + b.prob_treatment_better - 1.0) < 0.01


def test_credible_interval_brackets_the_lift():
    cs, cn, ts, tn = 100, 5000, 150, 5000
    res = bayesian.beta_binomial(cs, cn, ts, tn)
    true_lift = ts / tn - cs / cn
    assert res.ci_lower < true_lift < res.ci_upper
    assert res.ci_lower < res.ci_upper


def test_reproducible():
    a = bayesian.beta_binomial(100, 1000, 130, 1000, seed=42)
    b = bayesian.beta_binomial(100, 1000, 130, 1000, seed=42)
    assert a.prob_treatment_better == b.prob_treatment_better
