"""The dbt models on a few hand-made events, where every right answer is known."""
import duckdb
import pandas as pd
import pytest

from config import ROOT
from dbt_build import run_dbt_build
from simulator.sink import insert

# One experiment from June 1 to June 7. What happens, and what should come of it:
EVENTS = [
    # Two visits on one day. The second page failed, and nobody timed the third one.
    dict(user_id="ann", session_id="a1", ts="2026-06-01 10:00:00", load_time_ms=900.0, is_error=False),
    dict(user_id="ann", session_id="a1", ts="2026-06-01 10:00:30.500", is_error=True),
    # Only pages load, whatever a click says about itself.
    dict(user_id="ann", session_id="a1", ts="2026-06-01 10:02:00", event_type="click", load_time_ms=5.0, is_error=True),
    dict(user_id="ann", session_id="a1", ts="2026-06-01 10:05:00", event_type="purchase", revenue=20.0),
    dict(user_id="ann", session_id="a2", ts="2026-06-01 15:00:00", received_at=None),
    # One visit that goes on past midnight.
    dict(user_id="bob", session_id="b1", ts="2026-06-02 23:50:00", load_time_ms=1000.0, is_error=False),
    dict(user_id="bob", session_id="b1", ts="2026-06-02 23:58:00", load_time_ms=3000.0, is_error=False),
    dict(user_id="bob", session_id="b1", ts="2026-06-03 00:10:00", event_type="click"),
    # Before the assignment, after the end, delivered twice, and a bot: none of it counts.
    dict(user_id="cat", session_id="c0", ts="2026-05-31 12:00:00", event_type="purchase", revenue=99.0),
    dict(user_id="cat", session_id="c1", ts="2026-06-04 09:00:00", event_id="twice", load_time_ms=500.0, is_error=False),
    dict(user_id="cat", session_id="c1", ts="2026-06-04 09:00:00", event_id="twice", load_time_ms=500.0, is_error=False),
    dict(user_id="cat", session_id="c2", ts="2026-06-09 09:00:00", event_type="purchase", revenue=99.0),
    dict(user_id="cat", session_id="c3", ts="2026-06-04 10:00:00", is_bot=True),
    # Nobody assigned this user.
    dict(user_id="eve", session_id="e1", ts="2026-06-02 09:00:00", event_type="purchase", revenue=99.0),
    # History. The first one is from more than 14 days before the start.
    dict(user_id="cat", session_id="c8", ts="2026-05-17 23:59:59", event_type="purchase", revenue=7.0),
    dict(user_id="cat", session_id="c9", ts="2026-05-18 00:00:00", event_type="purchase", revenue=5.0),
    dict(user_id="cat", session_id="c9", ts="2026-05-18 00:01:00", event_type="click"),
    dict(user_id="bob", session_id="b9", ts="2026-05-20 12:00:00", event_type="purchase", revenue=50.0),
]
VARIANTS = {"ann": "treatment", "bob": "control", "cat": "control", "dan": "control"}   # dan never came


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("models")
    path = folder / "models.duckdb"
    events = pd.DataFrame([
        {"event_id": f"e{i}", "event_type": "pageview", "is_bot": False, "received_at": e["ts"], **e}
        for i, e in enumerate(EVENTS)
    ]).astype({"ts": "datetime64[us]", "received_at": "datetime64[us]", "is_error": "boolean"})
    assignments = pd.DataFrame([
        {"assignment_id": f"a_{user}", "experiment_id": "exp", "user_id": user, "variant": variant,
         "assigned_at": pd.Timestamp("2026-06-01")}
        for user, variant in VARIANTS.items()
    ])
    with duckdb.connect(str(path)) as con:
        con.execute((ROOT / "warehouse" / "schema.sql").read_text())
        insert(con, "events", events)
        insert(con, "assignments", assignments)
        con.execute("insert into raw.user_covariates by name select unnest(['bob', 'cat']) as user_id, "
                    "unnest([3.0, null]) as pre_exp_revenue")
        con.execute(
            "insert into raw.experiments by name select 'exp' as experiment_id, 'ctr' as primary_metric, "
            "['error_rate', 'error_rate', 'load_time_p50'] as guardrail_metrics, 0.5 as traffic_split, "
            "timestamp '2026-06-01' as start_date, timestamp '2026-06-08' as end_date"
        )
    run_dbt_build(path, work_dir=folder)
    with duckdb.connect(str(path), read_only=True) as con:
        yield lambda sql: con.execute(sql).fetchall()


def test_every_users_totals(built):
    assert built(
        "select user_id, sessions, session_seconds, pageviews, checked_pageviews, page_errors, "
        "list_sort(load_times), clicks, purchases, revenue, converted "     # they come in any order
        "from experiment_metrics order by user_id"
    ) == [
        ("ann", 2, 300.0, 3, 2, 1, [900.0], 1, 1, 20.0, 1),
        # A visit past midnight counts on both days, without the minutes in between.
        ("bob", 2, 480.0, 2, 2, 0, [1000.0, 3000.0], 1, 0, 0.0, 0),
        ("cat", 1, 0.0, 1, 1, 0, [500.0], 0, 0, 0.0, 0),
    ]


def test_every_day(built):
    assert built(
        "select user_id, event_date::varchar, sessions, session_seconds, pageviews, clicks "
        "from int_user_daily order by user_id, event_date"
    ) == [
        ("ann", "2026-06-01", 2, 300.0, 3, 1),
        ("bob", "2026-06-02", 1, 480.0, 2, 0),
        ("bob", "2026-06-03", 1, 0.0, 0, 1),
        ("cat", "2026-06-04", 1, 0.0, 1, 0),
    ]
    assert built(
        "select event_date::varchar, variant, ctr, error_rate, load_time_p50, session_duration "
        "from metric_timeseries order by event_date, variant"
    ) == [
        ("2026-06-01", "treatment", pytest.approx(1 / 3), 0.5, 900.0, 150.0),
        ("2026-06-02", "control", 0.0, 0.0, 2000.0, 480.0),
        ("2026-06-03", "control", None, None, None, 0.0),       # nobody opened a page
        ("2026-06-04", "control", 0.0, 0.0, 500.0, 0.0),
    ]


def test_sessions_end_after_half_an_hour_and_at_midnight(built):
    """Rebuilt from the timestamps alone, for everybody: also without an assignment."""
    assert built(
        "select user_id, session_start::varchar, event_count from int_sessions "
        "where user_id in ('ann', 'bob') and session_start >= '2026-06-01' order by user_id, session_start"
    ) == [
        ("ann", "2026-06-01 10:00:00", 4), ("ann", "2026-06-01 15:00:00", 1),
        ("bob", "2026-06-02 23:50:00", 2), ("bob", "2026-06-03 00:10:00", 1),
    ]


def test_what_everybody_spent_before_the_experiment(built):
    """From their events, unless it was given (bob)."""
    assert built("select user_id, revenue from int_pre_experiment order by 1") == [("bob", 50.0), ("cat", 104.0)]
    assert built("select user_id, pre_exp_revenue from experiment_metrics order by 1") == [
        ("ann", 0.0), ("bob", 3.0), ("cat", 104.0)]


def test_events_without_an_arrival_time_are_neither_late_nor_on_time(built):
    assert built("select variant, event_date::varchar, total_events from int_late_arrivals order by 1, 2") == [
        ("control", "2026-06-02", 2), ("control", "2026-06-03", 1), ("control", "2026-06-04", 1),
        ("treatment", "2026-06-01", 4)]         # of five


def test_guardrails_have_one_row_each_even_if_named_twice(built):
    assert built("select metric, variant, n_users, metric_value from guardrail_metrics order by all") == [
        ("error_rate", "control", 2, 0.0), ("error_rate", "treatment", 1, 0.5),
        ("load_time_p50", "control", 2, 1000.0), ("load_time_p50", "treatment", 1, 900.0),
    ]


@pytest.mark.parametrize("journey, steps", [
    ("pageview click add_to_cart purchase", 4),
    ("pageview click pageview add_to_cart click purchase add_to_cart", 4),      # on the first way through
    ("purchase add_to_cart click pageview", 1),
    ("pageview purchase click add_to_cart", 3),
    ("click pageview add_to_cart click purchase add_to_cart purchase", 4),
    ("pageview add_to_cart purchase", 1),
    ("click add_to_cart purchase", 0),                  # nothing to start from
    ("pageview&click&add_to_cart&purchase", 4),         # all within one second
])
def test_a_funnel_step_counts_only_after_the_one_before(journey, steps):
    model = (ROOT / "warehouse/dbt_project/models/intermediate/int_user_funnel.sql").read_text()
    events = [(kind, second) for second, kinds in enumerate(journey.split()) for kind in kinds.split("&")]
    with duckdb.connect() as con:
        con.execute("create table events (experiment_id text, user_id text, variant text, event_type text, event_ts timestamp)")
        con.executemany("insert into events select 'exp', 'ann', 'control', ?, make_timestamp(0) + to_seconds(?)", events)
        found = con.execute(model.replace("{{ ref('int_experiment_users') }}", "events")).fetchall()
    assert found == [("exp", "ann", "control", *(int(step < steps) for step in range(4)))]


def test_the_funnel_of_every_user(built):
    """Ann bought something, but without a cart."""
    assert built("select user_id, reached_pageview, reached_click, reached_cart, reached_purchase "
                 "from int_user_funnel order by user_id") == [
        ("ann", 1, 1, 0, 0), ("bob", 1, 1, 0, 0), ("cat", 1, 0, 0, 0)]
