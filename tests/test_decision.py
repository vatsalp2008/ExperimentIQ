"""The ship decision, end to end: known effect in, verdict out."""
import duckdb
import numpy as np
import pytest
from fastapi.testclient import TestClient

import analysis
import db


def _verdict(experiment_id):
    return analysis.analyze_experiment(experiment_id).decision


def _check(decision, name):
    return next(c for c in decision.checks if c.name == name)


def test_real_improvement_ships(make_experiment):
    d = _verdict(make_experiment(lift=0.15))
    assert d.verdict == "ship"
    assert d.safe_to_ship
    assert all(c.status == "pass" for c in d.checks)


def test_harmful_change_never_ships(make_experiment):
    """Regression: a significant LOSS used to count as 'safe to ship'."""
    eid = make_experiment(lift=-0.15)
    res = analysis.analyze_experiment(eid)
    # The result is significant and every other check is clean...
    assert res.primary.test.significant
    assert res.primary.test.estimate < 0
    assert not res.srm.is_srm
    # ...and it is still a "no".
    assert res.decision.verdict == "do_not_ship"
    assert not res.decision.safe_to_ship
    assert "worse" in res.decision.reason


def test_harm_is_reported_even_when_underpowered(make_experiment):
    # Too small to be "powered", but the damage is already clear.
    d = _verdict(make_experiment(n_users=3_000, lift=-0.35, min_effect=0.05))
    assert _check(d, "power").status == "fail"
    assert d.verdict == "do_not_ship"


def test_configured_uneven_split_is_not_srm(make_experiment):
    """Regression: every split other than 50/50 used to be blocked as SRM."""
    eid = make_experiment(split=0.3, lift=0.15)
    res = analysis.analyze_experiment(eid)
    assert res.srm.expected_split == pytest.approx(0.3)
    assert not res.srm.is_srm
    assert res.decision.verdict == "ship"


def test_srm_check_endpoint_uses_configured_split(make_experiment):
    from api.main import app

    eid = make_experiment(split=0.3, lift=0.15)
    body = TestClient(app).get(f"/health/srm/{eid}").json()
    assert body["expected_split"] == pytest.approx(0.3)
    assert body["is_srm"] is False


def test_wrong_split_invalidates_even_a_big_win(make_experiment):
    # Configured 30/70 but traffic came out 50/50: a pipeline bug.
    d = _verdict(make_experiment(split=0.3, observed_split=0.5, lift=0.3))
    assert d.verdict == "invalid"


def test_underpowered_win_keeps_running(make_experiment):
    # Significant, but far too small to have reliably found a 5% change.
    eid = make_experiment(n_users=4_000, lift=0.25, min_effect=0.05)
    res = analysis.analyze_experiment(eid)
    assert res.primary.test.significant
    assert res.decision.verdict == "keep_running"
    assert res.power.required_n > res.power.current_n


def test_no_effect_at_full_size_does_not_ship(make_experiment):
    d = _verdict(make_experiment(n_users=40_000, lift=0.0))
    assert _check(d, "power").status == "pass"
    assert d.verdict == "do_not_ship"
    assert "no significant improvement" in d.reason


def test_fading_effect_keeps_running(make_experiment):
    days = np.arange(21)
    d = _verdict(make_experiment(lift=0.15, daily_lift=0.05 + 0.5 * np.exp(-days / 4)))
    assert _check(d, "novelty").status == "fail"
    assert d.verdict == "keep_running"


def test_the_configured_primary_metric_decides(make_experiment):
    """Regression: the verdict always used revenue, whatever the experiment set."""
    only_clicks_moved = dict(n_users=40_000, lift=0.0, ctr_lift=0.20, guardrails=())
    d = _verdict(make_experiment(primary="ctr", **only_clicks_moved))
    assert "Click-through rate" in _check(d, "primary").detail
    assert d.verdict == "ship"

    d = _verdict(make_experiment(primary="revenue", **only_clicks_moved))
    assert "Revenue per user" in _check(d, "primary").detail
    assert d.verdict == "do_not_ship"


def test_a_broken_guardrail_blocks_a_winning_primary(make_experiment):
    """Regression: guardrails were calculated but nothing ever looked at them."""
    revenue_up_clicks_down = dict(lift=0.15, ctr_lift=-0.15)
    d = _verdict(make_experiment(guardrails=("ctr", "pageviews_per_session"),
                                 **revenue_up_clicks_down))
    assert _check(d, "primary").status == "pass"
    assert _check(d, "guardrails").status == "fail"
    assert d.verdict == "do_not_ship"
    assert d.reason.startswith("Click-through rate got significantly worse")

    # The same data ships if nobody asked to protect clicks, but the gap is shown.
    d = _verdict(make_experiment(guardrails=(), **revenue_up_clicks_down))
    assert d.verdict == "ship"
    assert _check(d, "guardrails").status == "warn"


def test_novelty_follows_the_primary_metric(make_experiment):
    res = analysis.analyze_experiment(make_experiment(primary="ctr", ctr_lift=0.2))
    assert res.novelty.metric == "ctr"


# --- Metrics where lower is better -------------------------------------------
def test_faster_pages_ship_and_slower_ones_do_not(make_experiment):
    """The same code, the other way round: down is the good news."""
    faster = analysis.analyze_experiment(make_experiment(primary="load_time_p95", load_lift=-0.15))
    assert faster.primary.test.estimate < 0
    assert "Load time (p95) is down" in _check(faster.decision, "primary").detail
    assert faster.decision.verdict == "ship"
    assert faster.decision.reason == "Load time (p95) improved and every check passed."

    slower = _verdict(make_experiment(primary="load_time_p95", load_lift=0.15))
    assert slower.verdict == "do_not_ship"
    assert slower.reason == "Load time (p95) got significantly worse."


def test_a_slower_page_blocks_a_win_in_sales(make_experiment):
    sells_more_loads_slower = dict(lift=0.15, load_lift=0.10)
    d = _verdict(make_experiment(guardrails=("load_time_p95", "ctr"), **sells_more_loads_slower))
    assert _check(d, "primary").status == "pass"
    assert d.verdict == "do_not_ship"
    assert d.reason.startswith("Load time (p95) got significantly worse")

    d = _verdict(make_experiment(guardrails=("load_time_p95",), lift=0.15, load_lift=-0.10))
    assert d.verdict == "ship"                     # faster is no reason to worry


def test_an_improvement_that_fades_is_caught_when_lower_is_better(make_experiment):
    days = np.arange(21)
    d = _verdict(make_experiment(primary="load_time_p50", load_lift=-0.15,
                                 daily_lift=0.05 + 0.5 * np.exp(-days / 4)))
    assert _check(d, "novelty").status == "fail"
    assert d.verdict == "keep_running"


# --- Nothing to measure ------------------------------------------------------
def test_a_guardrail_without_data_is_not_a_guardrail_that_held(make_experiment):
    from api.main import app

    unmeasured = dict(lift=0.15, pages_measured=False)
    eid = make_experiment(guardrails=("ctr", "error_rate", "load_time_p95"), **unmeasured)
    body = TestClient(app).get(f"/results/{eid}").json()
    decision = body["decision"]
    assert decision["verdict"] == "keep_running"
    assert "Error rate and load time (p95) can't be checked" in decision["reason"]
    assert next(c for c in decision["checks"] if c["name"] == "guardrails")["status"] == "fail"
    assert body["without_data"] == ["Error rate", "Load time (median)", "Load time (p95)"]
    assert not {"error_rate", "load_time_p50", "load_time_p95"} & {m["name"] for m in body["metrics"]}

    # Harm that is known already comes first, and metrics nobody asked about don't count.
    d = _verdict(make_experiment(guardrails=("error_rate", "ctr"), ctr_lift=-0.15, **unmeasured))
    assert d.verdict == "do_not_ship" and d.reason.startswith("Click-through rate")
    assert _verdict(make_experiment(guardrails=("ctr",), **unmeasured)).verdict == "ship"


def _nobody_buys(variants):
    with duckdb.connect(str(db.DUCKDB_PATH)) as con:
        con.execute(
            "update experiment_metrics set purchases = 0, converted = 0, revenue = 0 "
            "where variant in (select unnest(?))", [variants],
        )


def test_a_primary_metric_without_data_is_explained(make_experiment):
    from api.main import app

    client = TestClient(app)
    for primary, why in (
        ("load_time_p95", "Load time (p95): no values"),
        ("revenue", "Revenue per user: the same for everybody"),
    ):
        eid = make_experiment(primary=primary, pages_measured=False)
        _nobody_buys(["control", "treatment"])
        r = client.get(f"/results/{eid}")
        assert r.status_code == 404
        assert "primary metric has no usable data" in r.json()["detail"] and why in r.json()["detail"]


def test_sales_from_nothing_have_no_percentage(make_experiment):
    """Regression: a change from 0 is no finite percentage, and JSON can't hold that."""
    from api.main import app

    eid = make_experiment(primary="purchase_rate", n_users=4_000)
    _nobody_buys(["control"])
    r = TestClient(app).get(f"/results/{eid}")
    assert r.status_code == 200, r.text
    primary = r.json()["metrics"][0]
    assert primary["baseline"] == 0 and primary["change"] == "better"
    assert primary["test"]["effect_size"] is None and primary["relative_change"] is None


def test_decision_reaches_the_api(make_experiment):
    from api.main import app

    eid = make_experiment(lift=-0.15)
    body = TestClient(app).get(f"/results/{eid}").json()
    assert body["decision"]["verdict"] == "do_not_ship"
    assert body["safe_to_ship"] is False
    assert {c["name"] for c in body["decision"]["checks"]} == {
        "srm", "primary", "guardrails", "power", "novelty",
    }
