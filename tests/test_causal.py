"""Causal inference: DiD recovers a known effect; PSM improves covariate balance
and de-biases a confounded comparison."""
import numpy as np
import pandas as pd

from stats_engine.causal import did, psm


def test_did_recovers_injected_effect():
    rng = np.random.default_rng(0)
    n = 2000
    rows = []
    true_att = 5.0
    for treated in (0, 1):
        for post in (0, 1):
            base = 10 + 3 * treated + 4 * post          # group + time effects
            effect = true_att * (treated * post)         # DiD signal
            y = base + effect + rng.normal(0, 2, n)
            rows.append(pd.DataFrame({"y": y, "treated": treated, "post": post}))
    df = pd.concat(rows, ignore_index=True)

    res = did.difference_in_differences(df, outcome="y")
    assert abs(res.att - true_att) < 0.5
    assert res.p_value < 0.001
    assert res.ci_lower < true_att < res.ci_upper


def test_psm_reduces_covariate_imbalance_and_bias():
    rng = np.random.default_rng(1)
    n = 4000
    x = rng.normal(0, 1, n)  # confounder: drives both treatment and outcome
    # Treatment more likely for high-x units (selection bias).
    p_treat = 1 / (1 + np.exp(-1.5 * x))
    t = (rng.random(n) < p_treat).astype(int)
    true_effect = 2.0
    y = 3 * x + true_effect * t + rng.normal(0, 1, n)
    df = pd.DataFrame({"treated": t, "x": x, "y": y})

    # Naive (biased) difference in means over-states the effect due to confounding.
    naive = y[t == 1].mean() - y[t == 0].mean()
    assert naive > true_effect + 0.5

    res = psm.propensity_score_matching(df, "treated", ["x"], "y")
    # Matching removes most of the confounding bias: the matched ATT is close to
    # the true effect even though the naive estimate was far off.
    assert abs(res.att - true_effect) < 0.2
    assert abs(res.att - true_effect) < abs(naive - true_effect) / 3
    # ...and the matched groups are balanced (|SMD| < 0.1 is the usual bar).
    # Regression: counting each reused control once reported ~0.5 here.
    assert abs(res.smd_before["x"]) > 1
    assert abs(res.smd_after["x"]) < 0.1


def test_psm_balance_describes_the_matched_pairs():
    # One control is the best match for all three treated units. The matched
    # comparison group is that control three times over, not once.
    df = pd.DataFrame({
        "treated": [1, 1, 1, 0, 0, 0, 0],
        "x": [5.0, 5.1, 4.9, 5.0, 0.0, 0.1, -0.1],
        "y": [1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0],
    })
    res = psm.propensity_score_matching(df, "treated", ["x"], "y")
    assert res.n_matched_controls == 1
    assert abs(res.smd_after["x"]) < 1e-6


def test_did_parallel_trends_test_runs():
    rng = np.random.default_rng(2)
    frames = []
    for treated in (0, 1):
        for t_idx in range(6):
            post = 1 if t_idx >= 3 else 0
            y = 10 + 2 * treated + 1.5 * t_idx + 4 * (treated * post) + rng.normal(0, 1, 300)
            frames.append(pd.DataFrame({"y": y, "treated": treated, "post": post, "t": t_idx}))
    df = pd.concat(frames, ignore_index=True)
    res = did.difference_in_differences(df, outcome="y", time_col="t")
    # Trends are parallel pre-period (both slope 1.5), so no significant pre-trend.
    assert res.parallel_trends_p is not None
    assert res.parallel_trends_p > 0.05
