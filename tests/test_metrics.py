"""Metric catalog: roles, corrections, direction, and agreement with the dbt models."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

import db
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
        "session_seconds": sessions * rng.gamma(2.0, 60.0, n),
        "checked_pageviews": pageviews // 2, "page_errors": rng.binomial(pageviews // 2, 0.02),
        "load_times": [rng.lognormal(7, 0.5, k) for k in pageviews],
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
        ("session_duration", "secondary"), ("error_rate", "secondary"),
        ("load_time_p50", "secondary"), ("load_time_p95", "secondary"),
    ]
    primary, guardrails, secondary = results[0], results[1:3], results[3:]
    assert primary.adjusted_p_value == primary.test.p_value
    for r in guardrails:                                    # Bonferroni, two tests
        assert r.adjusted_p_value == pytest.approx(min(1, 2 * r.test.p_value))
    assert [r.adjusted_p_value for r in secondary] == pytest.approx(
        benjamini_hochberg([r.test.p_value for r in secondary]).adjusted_p_values
    )


def test_every_metric_is_what_its_description_says(arms):
    control, _ = arms
    pages = np.concatenate(control.load_times.tolist())
    total = control.drop(columns="load_times").sum()
    assert {r.metric.name: r.baseline for r in metrics.evaluate(*arms, primary="ctr")} == pytest.approx({
        "purchase_rate": total.purchases / total.sessions,
        "conversion_rate": control.converted.mean(),
        "revenue": control.revenue.mean(),
        "ctr": total.clicks / total.pageviews,
        "pageviews_per_session": total.pageviews / total.sessions,
        "session_duration": total.session_seconds / total.sessions,
        "error_rate": total.page_errors / total.checked_pageviews,     # not of every page view
        "load_time_p50": np.median(pages),
        "load_time_p95": np.quantile(pages, 0.95),
    })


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


@pytest.mark.parametrize("name, change_if_higher", [
    ("revenue", "better"), ("session_duration", "better"),
    ("error_rate", "worse"), ("load_time_p95", "worse"),
])
def test_better_and_worse_follow_the_metrics_direction(arms, name, change_if_higher):
    control, _ = arms
    column = metrics.get(name).numerator
    higher = control.assign(**{column: [1.3 * value for value in control[column]]})
    up, down = (
        metrics.measure(metrics.get(name), "primary", *pair)
        for pair in ((control, higher), (higher, control))
    )
    assert up.test.estimate > 0 > down.test.estimate
    assert {up.change, down.change} == {"better", "worse"} and up.change == change_if_higher


def test_a_metric_without_data_is_left_out_unless_it_decides(arms):
    """Nobody measured pages, and nobody bought anything."""
    empty = [
        arm.assign(checked_pageviews=0, page_errors=0, load_times=[[]] * len(arm),
                   purchases=0, converted=0, revenue=0.0)
        for arm in arms
    ]
    results = metrics.evaluate(*empty, primary="ctr", guardrails=["load_time_p95", "session_duration"])
    assert [(r.metric.name, r.role) for r in results] == [
        ("ctr", "primary"), ("session_duration", "guardrail"), ("pageviews_per_session", "secondary"),
    ]
    assert results[1].adjusted_p_value == results[1].test.p_value      # one guardrail, not two
    for name in ("load_time_p95", "error_rate", "purchase_rate", "revenue"):
        with pytest.raises(metrics.NotMeasurable, match=metrics.get(name).label[:9]):
            metrics.evaluate(*empty, primary=name)


def test_the_order_of_the_rows_changes_nothing(arms):
    """Regression: the database returns them in any order, and a user without a page load
    only counted if somebody with one came later."""
    def p_values(load_times_first):
        rows = [
            arm.assign(load_times=[ms if i % 10 else [] for i, ms in enumerate(arm.load_times)])
            .sort_values("load_times", key=lambda lists: lists.map(len), ascending=not load_times_first)
            for arm in arms
        ]
        return {r.metric.name: r.test.p_value for r in metrics.evaluate(*rows, primary="ctr")}

    assert p_values(load_times_first=True) == pytest.approx(p_values(load_times_first=False), rel=1e-9)


def test_values_are_shown_with_their_unit():
    p95, revenue = metrics.get("load_time_p95"), metrics.get("revenue")
    assert (p95.show(1234.5), p95.show(16.6, "+"), p95.show(-36.2)) == ("1234 ms", "+17 ms", "-36 ms")
    assert (revenue.show(14.234), revenue.show(-2.0, "+")) == ("14.23", "-2.00")
    assert p95.show(-0.3) == "0 ms"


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


# --- The dbt models, against the same numbers calculated in Python -----------
def test_each_users_totals_are_what_the_raw_events_say(warehouse):
    with db.read_conn() as con:
        events = con.execute(
            "select e.* from raw.events e join raw.assignments using (user_id) where not is_bot"
        ).df().drop_duplicates("event_id")
        mart = con.execute("select * from experiment_metrics").df().set_index("user_id")
    visits = events.groupby("session_id").ts.agg(["min", "max"])
    seconds = (visits["max"] - visits["min"]).dt.total_seconds()
    of_user = events.groupby("user_id")
    pages = events[events.event_type == "pageview"].groupby("user_id")
    expected = {
        "sessions": of_user.session_id.nunique(),
        "session_seconds": seconds.groupby(seconds.index.str.rsplit("_", n=1).str[0]).sum(),
        "pageviews": pages.size(),
        "checked_pageviews": pages.size(),
        "page_errors": pages.is_error.sum(),
        "clicks": of_user.event_type.agg(lambda t: (t == "click").sum()),
        "purchases": of_user.event_type.agg(lambda t: (t == "purchase").sum()),
        "revenue": of_user.revenue.sum(),
    }
    for column, values in expected.items():
        pd.testing.assert_series_equal(
            mart[column].astype(float), values.reindex(mart.index).astype(float),
            check_names=False, obj=column,
        )
    load_times = pages.load_time_ms.agg(lambda ms: sorted(ms.dropna()))
    assert mart.load_times.map(sorted).tolist() == load_times.reindex(mart.index).tolist()


def test_sql_calculates_every_metric_like_python(warehouse):
    with db.read_conn() as con:
        users = con.execute("select * from experiment_metrics").df()
        first_day = con.execute(
            "select *, (purchases > 0)::int as converted, 0 as pre_exp_revenue "
            "from int_user_daily where event_date = '2026-06-01'"
        ).df()
        daily = con.execute(
            "select * from metric_timeseries where event_date = '2026-06-01'"
        ).df().set_index("variant")
        guardrails = con.execute("select * from guardrail_metrics").df()

    def python(metric, rows):
        arms = [rows[rows.variant == variant] for variant in ("control", "treatment")]
        result = metrics.measure(metric, "secondary", *arms)
        return [result.baseline, result.treated]

    for metric in metrics.CATALOG.values():
        sql = daily.loc[["control", "treatment"], metric.name].tolist()
        assert sql == pytest.approx(python(metric, first_day)), metric.name

    assert sorted(guardrails.metric.unique()) == ["ctr", "error_rate", "load_time_p95", "revenue"]
    for name, rows in guardrails.groupby("metric"):
        rows = rows.sort_values("variant")
        assert rows.variant.tolist() == ["control", "treatment"]
        assert rows.metric_value.tolist() == pytest.approx(python(metrics.get(name), users)), name
        assert rows.n_users.tolist() == users.groupby("variant").size().tolist()


def test_sessions_rebuilt_from_timestamps_are_the_real_ones(warehouse):
    """The 30-minute rule never sees a session id, and finds the same sessions."""
    with db.read_conn() as con:
        differences = con.execute("""
            with really as (
                select user_id, min(event_ts), max(event_ts), count(*)
                from stg_events group by user_id, session_id
            ), rebuilt as (
                select user_id, session_start, session_end, event_count from int_sessions
            )
            select count(*) from ((from really except all from rebuilt)
                                  union all (from rebuilt except all from really))
        """).fetchone()[0]
        n_sessions = con.execute("select count(*) from int_sessions").fetchone()[0]
    assert differences == 0 and n_sessions > 20_000
