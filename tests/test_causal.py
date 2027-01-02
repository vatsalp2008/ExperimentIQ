"""Causal inference: DiD recovers a known effect; PSM improves covariate balance
and de-biases a confounded comparison."""
import numpy as np
import pandas as pd
import pytest

import analysis
import db
from stats_engine.causal import did, psm
from stats_engine.hypothesis import t_test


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


def _panel(rng, *, units=60, weeks=16, launch=8, effect=5.0, extra_growth=0.0):
    """Two groups of stores over time. Stores differ, both groups grow, and noise
    carries over from one week to the next, as it does in real sales."""
    treated, t = np.repeat([0, 1], units), np.arange(weeks)
    noise = rng.normal(0, 4, (2 * units, weeks))
    for w in range(1, weeks):
        noise[:, w] = 0.7 * noise[:, w - 1] + np.sqrt(1 - 0.7**2) * noise[:, w]
    y = 50 + 8 * treated[:, None] + rng.normal(0, 6, 2 * units)[:, None] + 0.6 * t + noise
    y += extra_growth * np.outer(treated, t)
    y[:, launch:] += effect * treated[:, None]
    return pd.DataFrame({
        "y": y.ravel(), "store": np.repeat(np.arange(2 * units), weeks),
        "week": np.tile(t, 2 * units), "treated": np.repeat(treated, weeks),
        "post": np.tile((t >= launch).astype(int), 2 * units),
    })


@pytest.mark.parametrize("weeks", [2, 16])      # before/after only, and many weeks
def test_did_intervals_hold_the_true_effect_95_percent_of_the_time(weeks):
    """Regression: repeated measurements of one store were treated as independent. The
    intervals were twice too wide for two periods and too narrow for many."""
    rng = np.random.default_rng(1)
    held = []
    for _ in range(400):
        panel = _panel(rng, weeks=weeks, launch=weeks // 2)
        res = did.difference_in_differences(panel, "y", unit_col="store")
        held.append(res.ci_lower <= 5.0 <= res.ci_upper)
    assert 0.92 < np.mean(held) < 0.98


def test_gaps_are_flat_before_the_launch_and_average_to_the_effect_after_it():
    panel = _panel(np.random.default_rng(3), units=400)
    gaps = did.gap_by_period(panel, "y", unit_col="store", time_col="week")
    assert [g.period for g in gaps] == list(range(16))
    res = did.difference_in_differences(panel, "y", time_col="week", unit_col="store")
    assert np.mean([g.gap for g in gaps[8:]]) == pytest.approx(res.att)
    assert all(abs(g.gap) < 1 for g in gaps[:8]) and all(g.gap > 3.5 for g in gaps[8:])
    assert all(g.ci_lower < g.gap < g.ci_upper for g in gaps)
    # The averages themselves are plain ones.
    assert gaps[0].treated == pytest.approx(panel[(panel.week == 0) & (panel.treated == 1)].y.mean())
    assert res.parallel_trends_p > 0.05


def test_groups_that_drift_apart_before_the_launch_are_noticed():
    """Without a launch effect, a region that simply grows faster looks like a success.
    The parallel-trends check has to say so."""
    panel = _panel(np.random.default_rng(4), units=200, effect=0.0, extra_growth=0.5)
    res = did.difference_in_differences(panel, "y", time_col="week", unit_col="store")
    assert res.ci_lower > 2                      # a confident, wrong answer
    assert res.parallel_trends_p < 0.001         # with a clear warning
    gaps = did.gap_by_period(panel, "y", unit_col="store", time_col="week")
    assert gaps[0].ci_upper < 0 < gaps[7].ci_lower


def test_did_on_an_experiment_compares_how_much_each_user_changed(make_experiment):
    """With one row before and one after, clustered DiD is exactly that comparison."""
    experiment = make_experiment(n_users=4_000, lift=0.3)
    with db.read_conn() as con:
        m = con.execute("select variant, revenue - pre_exp_revenue as change from experiment_metrics").df()
    expected = t_test(*(m[m.variant == v].change for v in ("control", "treatment")))

    res = analysis.run_causal_demo(experiment).did
    assert res["att"] == pytest.approx(expected.estimate)
    assert res["ci_lower"] == pytest.approx(expected.ci_lower, rel=0.01)
    assert res["ci_upper"] == pytest.approx(expected.ci_upper, rel=0.01)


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


@pytest.mark.parametrize("n_neighbors", [1, 3])
def test_psm_intervals_hold_the_true_effect_95_percent_of_the_time(n_neighbors):
    """Regression: pairs with the same control counted as independent, and the intervals
    held the true effect only 75 percent of the time."""
    rng = np.random.default_rng(5)
    held = []
    for _ in range(400):
        x = rng.normal(0, 1, 1_000)
        t = (rng.random(1_000) < 1 / (1 + np.exp(-x))).astype(int)
        df = pd.DataFrame({"treated": t, "x": x, "y": 3 * x + 2 * t + rng.normal(0, 2, 1_000)})
        res = psm.propensity_score_matching(df, "treated", ["x"], "y", n_neighbors=n_neighbors)
        held.append(res.ci_lower < 2 < res.ci_upper)
    assert 0.92 < np.mean(held) < 0.98


def test_psm_standard_error_follows_the_formula_of_abadie_and_imbens():
    """Written out for every single user. With one covariate, the nearest score is the
    nearest covariate."""
    rng = np.random.default_rng(6)
    x = rng.normal(0, 1, 80)
    t = (rng.random(80) < 1 / (1 + np.exp(-x))).astype(int)
    df = pd.DataFrame({"treated": t, "x": x, "y": x + 2 * t + rng.normal(0, 1, 80)})
    controls = df[df.treated == 0]

    def nearest(x, units, n):
        return (units.x - x).abs().nsmallest(n).index

    used, gaps = dict.fromkeys(controls.index, 0), []
    for user in df[df.treated == 1].itertuples():
        pair = nearest(user.x, controls, 2)
        gaps.append(user.y - controls.y[pair].mean())
        for i in pair:
            used[i] += 1
    att = np.mean(gaps)
    total = sum((gap - att) ** 2 for gap in gaps)
    for i, times in used.items():
        others = controls.drop(i)
        spread = (controls.y[i] - others.y[nearest(controls.x[i], others, 4)].mean()) ** 2 * 4 / 5
        total += times * (times - 1) / 2**2 * spread

    res = psm.propensity_score_matching(df, "treated", ["x"], "y", n_neighbors=2)
    assert max(used.values()) > 3
    assert res.att == pytest.approx(att)
    assert res.att_std_err == pytest.approx(np.sqrt(total) / len(gaps))
    assert res.ci_upper - res.ci_lower == pytest.approx(2 * 1.959964 * res.att_std_err)


@pytest.mark.filterwarnings("ignore")       # the balance can't be measured with one
def test_psm_with_a_single_control():
    df = pd.DataFrame({"treated": [1, 1, 0], "x": [1.0, 2.0, 0.0], "y": [3.0, 5.0, 1.0]})
    res = psm.propensity_score_matching(df, "treated", ["x"], "y", n_neighbors=3)
    assert res.att == pytest.approx(3.0) and np.isfinite(res.att_std_err)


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
