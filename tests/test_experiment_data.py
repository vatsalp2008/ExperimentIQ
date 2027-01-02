"""Simulated data for new experiments: known effect in, right verdict out."""
import multiprocessing
import uuid
from concurrent.futures import ProcessPoolExecutor

import duckdb
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import analysis
import benchmark
import cli
import db
import experiment_data
from config import ROOT
from dbt_build import run_dbt_build
from simulator import scenarios
from simulator.ecommerce_simulator import SimConfig, build_assignments, generate_events
from simulator.user_profiles import generate_users
from stats_engine import metrics

# id: scenario, primary metric, guardrails, share in treatment, checks that should fail
EXPERIMENTS = {
    "winner": ("winner", "purchase_rate", ["ctr"], 0.5, []),
    "winner_30_70": ("winner", "conversion_rate", ["revenue"], 0.3, []),
    "no_effect": ("no_effect", "revenue", ["ctr"], 0.5, ["primary"]),
    "harmful": ("harmful", "revenue", ["ctr", "error_rate"], 0.5, ["primary", "guardrails"]),
    "fading": ("fading", "ctr", ["revenue"], 0.5, ["novelty"]),
    "breach": ("guardrail_breach", "purchase_rate", ["conversion_rate", "ctr"], 0.5, ["guardrails"]),
    # With metrics where lower is better.
    "faster": ("winner", "load_time_p95", ["error_rate", "session_duration"], 0.5, []),
    "slow_page": ("guardrail_breach", "purchase_rate", ["load_time_p95"], 0.5, ["guardrails"]),
}


def _define(con, experiment_id, primary, guardrails, split):
    con.execute(
        "insert into raw.experiments by name select ? as experiment_id, ? as name, "
        "? as primary_metric, ? as guardrail_metrics, ? as traffic_split, "
        "0.1 as min_effect, 'draft' as status",
        [experiment_id, experiment_id, primary, guardrails, split],
    )


def _load(path, experiment_id, scenario):
    """Runs in a process of its own; they queue up for the file (see db.py)."""
    db.DUCKDB_PATH = path
    experiment_data.load(experiment_id, scenario)


@pytest.fixture(scope="module")
def scenario_warehouse(tmp_path_factory):
    """One warehouse with an experiment per scenario, at the default size."""
    tmp = tmp_path_factory.mktemp("scenarios")
    path = tmp / "scenarios.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute((ROOT / "warehouse" / "schema.sql").read_text())
        for eid, (_, primary, guardrails, split, _) in EXPERIMENTS.items():
            _define(con, eid, primary, guardrails, split)
    with ProcessPoolExecutor(3, multiprocessing.get_context("spawn")) as pool:
        for job in [pool.submit(_load, path, eid, e[0]) for eid, e in EXPERIMENTS.items()]:
            job.result()
    with duckdb.connect(str(path)) as con:        # still running, no end planned
        con.execute("update raw.experiments set end_date = null where experiment_id = 'winner'")
    run_dbt_build(path, work_dir=tmp)
    return path


@pytest.mark.parametrize("experiment_id", EXPERIMENTS)
def test_the_platform_finds_the_right_answer(scenario_warehouse, experiment_id, monkeypatch):
    monkeypatch.setattr(db, "DUCKDB_PATH", scenario_warehouse)
    scenario, *_, should_fail = EXPERIMENTS[experiment_id]
    decision = analysis.analyze_experiment(experiment_id).decision
    assert decision.verdict == scenarios.get(scenario).expected_verdict
    # ...and for the right reason.
    assert [c.name for c in decision.checks if c.status == "fail"] == should_fail


def test_an_experiment_without_an_end_date_is_analyzed(scenario_warehouse):
    """Regression: its events were compared with a missing date, so none counted."""
    with duckdb.connect(str(scenario_warehouse), read_only=True) as con:
        assert benchmark.run(con, "winner", runs=1).rows_match


def test_a_guardrail_breach_needs_a_guardrail_that_moves_separately():
    with pytest.raises(ValueError, match="for example revenue per user"):
        scenarios.effect_for("guardrail_breach", "purchase_rate", [])
    with pytest.raises(ValueError):     # both are about buying
        scenarios.effect_for("guardrail_breach", "purchase_rate", ["conversion_rate"])


def test_a_breach_is_possible_for_every_metric_in_the_catalog():
    for primary in metrics.CATALOG:
        others = [name for name in metrics.CATALOG if name != primary]
        effect = scenarios.effect_for("guardrail_breach", primary, others)
        gains = [effect.clicks, effect.purchases, effect.order_value, effect.pageviews,
                 effect.session_time, -effect.load_time, -effect.errors]
        assert max(gains) > 0 > min(gains) and gains.count(0) == 5


def test_the_demo_data_is_what_the_readme_was_measured_on():
    """The simulator keeps growing options. None may change the demo: every number in
    the README comes from exactly this data."""
    cfg = SimConfig()
    users = generate_users(cfg.n_users)
    events = generate_events(users, build_assignments(users, cfg), cfg)
    assert len(events) == 228_368
    assert (events.event_type == "click").sum() == 13_464
    assert events.revenue.sum() == pytest.approx(292_375.97, abs=0.01)
    assert events.is_error.sum() == 3_082
    assert events.load_time_ms.sum() == pytest.approx(239_905_718.4, abs=0.1)
    assert events.load_time_ms.notna().sum() == (events.is_error == False).sum()  # noqa: E712


def test_traffic_is_busy_in_the_evening_and_no_session_passes_midnight():
    cfg = SimConfig(n_users=2_000, n_days=7)
    users = generate_users(cfg.n_users)
    events = generate_events(users, build_assignments(users, cfg), cfg)
    session = events.groupby("session_id").ts.agg(["min", "max"])
    per_hour = session["min"].dt.hour.value_counts()
    assert per_hour[20] > 5 * per_hour[3]
    assert (session["min"].dt.date == session["max"].dt.date).all()


# --- Through the API, next to the demo experiment ----------------------------
@pytest.fixture
def client(warehouse_copy):
    from api.main import app

    return TestClient(app)


@pytest.fixture
def new_experiment(client):
    eid = f"data_{uuid.uuid4().hex[:8]}"
    r = client.post("/experiments", json={"experiment_id": eid, "name": "T"})
    assert r.status_code == 201
    assert r.json()["assigned_users"] == 0
    return eid


def _raw_counts(experiment_id):
    """(assignments, covariates, events) of one experiment's users."""
    with db.read_conn() as con:
        return con.execute(
            "with u as (select user_id from raw.assignments where experiment_id = ?) "
            "select (from (select count(*) from u)), "
            "(from (select count(*) from raw.user_covariates where user_id in (from u))), "
            "(from (select count(*) from raw.events where user_id in (from u)))",
            [experiment_id],
        ).fetchone()


def test_without_events_every_readout_says_what_is_missing(client, new_experiment):
    """Regression: the SRM check blamed missing assignments, even if there were some."""
    for readout in ("results/{}", "results/{}/sequential", "health/srm/{}", "causal/{}", "benchmark/{}"):
        r = client.get(readout.format(new_experiment))
        assert r.status_code == 404 and "no events" in r.json()["detail"], readout
    for command in ("run-experiment", "causal-demo", "sql-benchmark"):
        result = CliRunner().invoke(cli.app, [command, "--experiment-id", new_experiment])
        assert result.exit_code == 1 and "no events" in result.output, command


def test_generated_data_gives_results_and_leaves_the_demo_alone(client, new_experiment):
    demo = client.get("/results/exp_001").json()
    r = client.post(f"/experiments/{new_experiment}/data",
                    json={"scenario": "harmful", "n_users": 2_000, "n_days": 7})
    assert r.status_code == 201, r.text
    assert _raw_counts(new_experiment) == (2_000, 2_000, r.json()["n_events"])

    definition = client.get(f"/experiments/{new_experiment}").json()
    assert definition["assigned_users"] == 2_000
    assert definition["status"] == "running"      # it was a draft
    assert definition["end_date"] > definition["start_date"]
    history = client.get(f"/registry/experiments/{new_experiment}/versions").json()
    assert [v["status"] for v in history] == ["draft", "running"]

    assert client.get(f"/results/{new_experiment}").json()["n_control"] > 0
    after = client.get("/results/exp_001").json()
    assert after["decision"] == demo["decision"]
    assert (after["n_control"], after["n_treatment"]) == (demo["n_control"], demo["n_treatment"])
    for new, old in zip(after["metrics"], demo["metrics"], strict=True):
        # Not exactly equal: the rows are added up in a different order.
        assert new["test"]["estimate"] == pytest.approx(old["test"]["estimate"], rel=1e-9)
        assert new["test"]["p_value"] == pytest.approx(old["test"]["p_value"], rel=1e-9)


def test_only_users_who_can_take_part_are_generated(client):
    rules = {"countries": ["DE", "FR"], "devices": ["desktop"], "max_account_age_days": 0}
    client.post("/experiments", json={
        "experiment_id": "new_users", "name": "T", "primary_metric": "revenue", "targeting": rules})
    r = client.post("/experiments/new_users/data", json={"n_users": 3_000, "n_days": 7})
    assert r.status_code == 201, r.text
    with db.read_conn() as con:
        users = con.execute(
            "select c.*, a.eligibility::varchar as why from raw.user_covariates c "
            "join raw.assignments a using (user_id) where experiment_id = 'new_users'").df()
    assert len(users) == 3_000
    assert set(users.country) == {"DE", "FR"} and set(users.device_type) == {"desktop"}
    assert set(users.account_age_days) == {0}
    assert set(users.why) == {
        '{"country": "%s", "device_type": "desktop", "account_age_days": 0}' % c for c in ("DE", "FR")}

    # They have no history from before they joined, so CUPED has nothing to work with.
    assert users[["pre_exp_revenue", "pre_exp_sessions", "pre_exp_purchases"]].eq(0).all(axis=None)
    results = client.get("/results/new_users").json()
    revenue = next(m for m in results["metrics"] if m["name"] == "revenue")
    assert revenue["cuped"]["variance_reduction_pct"] == 0
    assert revenue["test"]["p_value"] == revenue["unadjusted"]["p_value"]


def test_data_is_only_replaced_when_asked(client, new_experiment, monkeypatch):
    monkeypatch.setattr(experiment_data, "run_dbt_build", lambda path: None)   # raw layer only
    url, small = f"/experiments/{new_experiment}/data", {"n_users": 1_000, "n_days": 7}
    demo = _raw_counts("exp_001")
    first = client.post(url, json=small).json()
    before = _raw_counts(new_experiment)

    refused = client.post(url, json=small)
    assert refused.status_code == 409 and "1,000 users" in refused.json()["detail"]
    assert _raw_counts(new_experiment) == before

    # Replaced, not added to. The same request gives the same data.
    assert client.post(url, json={**small, "replace": True}).json() == first
    assert _raw_counts(new_experiment) == before
    assert client.post(url, json={**small, "n_users": 1_500, "replace": True}).status_code == 201
    assert _raw_counts(new_experiment)[:2] == (1_500, 1_500)
    assert _raw_counts("exp_001") == demo


def test_two_loads_at_once_do_not_double_the_data(client, new_experiment, monkeypatch):
    simulate = experiment_data.generate_events

    def overtaken(*args):            # while this one simulates, another one finishes
        monkeypatch.setattr(experiment_data, "generate_events", simulate)
        experiment_data.load(new_experiment, n_users=1_000, n_days=7)
        return simulate(*args)

    monkeypatch.setattr(experiment_data, "generate_events", overtaken)
    with pytest.raises(experiment_data.DataExistsError):
        experiment_data.load(new_experiment, n_users=1_000, n_days=7)
    assert _raw_counts(new_experiment)[:2] == (1_000, 1_000)


def test_bad_requests_are_refused_before_anything_changes(client, new_experiment):
    url = f"/experiments/{new_experiment}/data"
    assert client.post("/experiments/nope/data", json={}).status_code == 404
    for body, why in (
        ({"scenario": "miracle"}, "unknown scenario"),
        ({"scenario": "guardrail_breach"}, "needs a guardrail"),
        ({"n_users": 10}, "1000"),
        ({"n_days": 90}, "28"),
    ):
        r = client.post(url, json=body)
        assert r.status_code == 422 and why in r.text
    assert _raw_counts(new_experiment) == (0, 0, 0)
    assert client.get(f"/experiments/{new_experiment}").json()["status"] == "draft"


@pytest.mark.parametrize("bad_id", ["", "has space", "a/b", "x" * 65, "line\n"])
def test_an_id_that_breaks_urls_is_rejected(client, bad_id):
    r = client.post("/experiments", json={"experiment_id": bad_id, "name": "T"})
    assert r.status_code == 422 and "up to 64 letters" in r.text
