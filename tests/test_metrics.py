"""Metric catalog: roles, corrections, and agreement with the dbt models."""
from dataclasses import replace

import duckdb
import numpy as np
import pandas as pd
import pytest

from config import DUCKDB_PATH
from stats_engine import metrics
from stats_engine.multiple_testing import benjamini_hochberg


def _arm(rng, n=4_000, lift=0.0):
    sessions = 1 + rng.poisson(3, n)
    pageviews = sessions + rng.poisson(1.5 * sessions)
    purchases = rng.binomial(sessions, 0.1 * (1 + lift))
    pre = rng.gamma(2.0, 10.0, n)
    return pd.DataFrame({
        "sessions": sessions, "pageviews": pageviews, "purchases": purchases,
        "clicks": rng.binomial(pageviews, 0.06), "converted": (purchases > 0).astype(int),
        "revenue": purchases * (20 + pre), "pre_exp_revenue": pre,
    })


@pytest.fixture(scope="module")
def arms():
    rng = np.random.default_rng(1)
    return _arm(rng), _arm(rng, lift=0.1)


def test_each_role_is_corrected_on_its_own(arms):
    # "revenue" twice and the primary among the guardrails must not count as tests.
    results = metrics.evaluate(
        *arms, primary="ctr", guardrails=["revenue", "ctr", "revenue", "purchase_rate"]
    )
    assert [(r.metric.name, r.role) for r in results] == [
        ("ctr", "primary"),
        ("revenue", "guardrail"), ("purchase_rate", "guardrail"),
        ("conversion_rate", "secondary"), ("pageviews_per_session", "secondary"),
    ]
    primary, guardrails, secondary = results[0], results[1:3], results[3:]
    assert primary.adjusted_p_value == primary.test.p_value
    for r in guardrails:                                    # Bonferroni, two tests
        assert r.adjusted_p_value == pytest.approx(min(1, 2 * r.test.p_value))
    assert [r.adjusted_p_value for r in secondary] == pytest.approx(
        benjamini_hochberg([r.test.p_value for r in secondary]).adjusted_p_values
    )


def test_every_metric_can_be_primary_with_all_others_as_guardrails(arms):
    for name in metrics.CATALOG:
        results = metrics.evaluate(*arms, primary=name, guardrails=list(metrics.CATALOG))
        assert results[0].metric.name == name
        assert [r.role for r in results[1:]] == ["guardrail"] * (len(metrics.CATALOG) - 1)


def test_change_is_judged_on_the_corrected_p_value(arms):
    r = metrics.evaluate(*arms, primary="revenue")[0]
    down = replace(r, test=replace(r.test, estimate=-1.0, p_value=0.03))
    assert replace(down, adjusted_p_value=0.03).change == "worse"
    assert replace(down, adjusted_p_value=0.06).change == "none"


def test_per_user_values_carry_the_metric_effect(arms):
    """The mSPRT runs on these, so they must say the same thing as the metric's test."""
    for r in metrics.evaluate(*arms, primary="purchase_rate"):
        control, treatment = r.values
        assert treatment.mean() - control.mean() == pytest.approx(r.test.estimate)
        std_err = np.sqrt(control.var(ddof=1) / len(control) + treatment.var(ddof=1) / len(treatment))
        assert std_err == pytest.approx(r.test.std_err)


def test_unknown_metric_is_named_in_the_error(arms):
    with pytest.raises(ValueError, match="unknown metric 'vibes'.*purchase_rate"):
        metrics.evaluate(*arms, primary="vibes")


def test_dbt_builds_a_daily_column_for_every_metric(warehouse):
    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)
    try:
        columns = {row[0] for row in con.execute("describe metric_timeseries").fetchall()}
        assert set(metrics.CATALOG) <= columns
        # The daily rows add up to the per-user totals every test is based on.
        mismatched = con.execute("""
            select count(*) from experiment_metrics m
            full join (
                select experiment_id, user_id, sum(sessions) as sessions,
                       sum(pageviews) as pageviews, sum(clicks) as clicks,
                       sum(purchases) as purchases, sum(revenue) as revenue
                from int_user_daily group by all
            ) d using (experiment_id, user_id)
            where (m.sessions, m.pageviews, m.clicks, m.purchases)
                  is distinct from (d.sessions, d.pageviews, d.clicks, d.purchases)
               or abs(m.revenue - d.revenue) > 1e-6
        """).fetchone()[0]
        assert mismatched == 0
    finally:
        con.close()
