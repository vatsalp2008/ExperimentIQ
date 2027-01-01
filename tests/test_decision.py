"""The ship decision, end to end: known effect in, verdict out."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

import analysis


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
    assert "no significant gain" in d.reason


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


def test_decision_reaches_the_api(make_experiment):
    from api.main import app

    eid = make_experiment(lift=-0.15)
    body = TestClient(app).get(f"/results/{eid}").json()
    assert body["decision"]["verdict"] == "do_not_ship"
    assert body["safe_to_ship"] is False
    assert {c["name"] for c in body["decision"]["checks"]} == {
        "srm", "primary", "guardrails", "power", "novelty",
    }
