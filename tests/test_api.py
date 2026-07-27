"""API tests via FastAPI TestClient.

A session fixture guarantees the DuckDB warehouse exists (seeds a small dataset
and runs dbt in-process if the marts are missing), so these tests are
self-contained and CI-safe.
"""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from config import DUCKDB_PATH, ROOT


@pytest.fixture(scope="session", autouse=True)
def warehouse():
    from api.db import marts_exist

    if not marts_exist():
        # Seed a small dataset...
        from simulator.ecommerce_simulator import (
            SimConfig, build_assignments, build_experiment_row,
            build_experiment_version_row, generate_events,
        )
        from simulator.sink import DuckDBSink
        from simulator.user_profiles import generate_covariates, generate_users

        cfg = SimConfig(n_users=3000, n_days=14)
        users = generate_users(cfg.n_users)
        sink = DuckDBSink(reset=True)
        sink.write("experiments", build_experiment_row(cfg))
        sink.write("experiment_versions", build_experiment_version_row(cfg))
        sink.write("user_covariates", generate_covariates(users))
        assignments = build_assignments(users, cfg)
        sink.write("assignments", assignments)
        sink.write("events", generate_events(users, assignments, cfg))
        sink.close()

        # ...then build the dbt marts in-process.
        from dbt.cli.main import dbtRunner

        os.environ["EXPERIMENTIQ_DUCKDB"] = str(DUCKDB_PATH)
        dbt_dir = str(ROOT / "warehouse" / "dbt_project")
        res = dbtRunner().invoke(
            ["build", "--project-dir", dbt_dir, "--profiles-dir", dbt_dir]
        )
        assert res.success, "dbt build failed in test fixture"
    yield


@pytest.fixture(scope="session")
def client():
    from api.main import app

    return TestClient(app)


def test_root(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.json()["service"] == "ExperimentIQ"


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["warehouse_ready"] is True


def test_list_and_get_experiment(client):
    r = client.get("/experiments")
    assert r.status_code == 200
    ids = [e["experiment_id"] for e in r.json()]
    assert "exp_001" in ids

    r = client.get("/experiments/exp_001")
    assert r.status_code == 200
    assert r.json()["experiment_id"] == "exp_001"

    assert client.get("/experiments/does_not_exist").status_code == 404


def test_create_and_transition_experiment(client):
    eid = f"test_{uuid.uuid4().hex[:8]}"
    r = client.post("/experiments", json={"experiment_id": eid, "name": "T", "traffic_split": 0.5})
    assert r.status_code == 201
    assert r.json()["status"] == "draft"

    # Duplicate create -> 409.
    assert client.post("/experiments", json={"experiment_id": eid, "name": "T"}).status_code == 409

    r = client.post(f"/experiments/{eid}/start")
    assert r.status_code == 200
    assert r.json()["status"] == "running"

    assert client.post(f"/experiments/{eid}/bogus").status_code == 400


def test_results(client):
    r = client.get("/results/exp_001")
    assert r.status_code == 200
    body = r.json()
    assert body["n_control"] > 0 and body["n_treatment"] > 0
    assert not body["srm"]["is_srm"]
    # Revenue effect is real in the simulator.
    assert body["revenue_welch"]["estimate"] > 0
    assert body["cuped"]["variance_reduction_pct"] > 0
    assert len(body["obf_nominal_boundaries"]) == 5
    # Bayesian view agrees treatment is better on the conversion metric.
    assert body["bayesian"]["prob_treatment_better"] > 0.5

    assert client.get("/results/nope").status_code == 404


def test_srm_health(client):
    r = client.get("/health/srm/exp_001")
    assert r.status_code == 200
    assert r.json()["is_srm"] is False


def test_power_endpoint(client):
    r = client.get("/meta/power", params={"baseline_rate": 0.05, "mde": 0.01})
    assert r.status_code == 200
    body = r.json()
    assert body["n_per_variant"] > 0
    assert body["total_n"] == 2 * body["n_per_variant"]
    # Invalid input -> 422.
    assert client.get("/meta/power", params={"baseline_rate": 1.5, "mde": 0.01}).status_code == 422


def test_timeseries_endpoint(client):
    r = client.get("/experiments/exp_001/timeseries")
    assert r.status_code == 200
    pts = r.json()
    assert len(pts) > 0
    assert {p["variant"] for p in pts} <= {"control", "treatment"}


def test_causal_endpoint(client):
    r = client.get("/causal/exp_001")
    assert r.status_code == 200
    body = r.json()
    assert "att" in body["did"]
    # PSM recovers the injected +8 effect (naive is biased high).
    assert abs(body["psm"]["att"] - 8.0) < 1.0
    assert body["psm"]["naive_estimate"] > body["psm"]["att"]
    # Synthetic control recovers its injected +7 effect with a good pre-period fit.
    sc = body["synthetic_control"]
    assert abs(sc["att"] - sc["true_effect"]) < 1.5
    assert sc["pre_rmse"] < 2.0
    assert len(sc["treated"]) == len(sc["synthetic"]) == len(sc["weeks"])


def test_interference_endpoint(client):
    r = client.get("/interference")
    assert r.status_code == 200
    body = r.json()
    # Cluster scenario: naive test rejects, cluster test does not; clustering present.
    assert body["cluster"]["naive_p_value"] < 0.05
    assert body["cluster"]["cluster_p_value"] > 0.05
    assert body["cluster"]["design_effect"] > 1
    # Spillover detected with points for plotting.
    assert body["spillover"]["is_present"] is True
    assert len(body["spillover"]["points"]) > 0


def test_query_endpoint(client):
    r = client.post("/query", json={"sql": "select variant, count(*) n from experiment_metrics group by 1 order by 1"})
    assert r.status_code == 200
    body = r.json()
    assert body["columns"] == ["variant", "n"]
    assert body["row_count"] == 2
    # Non-read-only statements are rejected.
    assert client.post("/query", json={"sql": "drop table experiment_metrics"}).status_code == 422
    assert client.post("/query", json={"sql": "select 1; select 2"}).status_code == 422


def test_registry_list_and_versions(client):
    r = client.get("/registry/experiments")
    assert r.status_code == 200
    exps = r.json()
    assert any(e["experiment_id"] == "exp_001" for e in exps)
    assert all(e["version"] >= 1 and e["config_hash"] for e in exps)

    # status filter
    running = client.get("/registry/experiments", params={"status": "running"}).json()
    assert all(e["status"] == "running" for e in running)

    hist = client.get("/registry/experiments/exp_001/versions")
    assert hist.status_code == 200
    assert hist.json()[0]["version"] == 1


def test_registry_publish_new_version(client):
    # State-robust (the warehouse persists across runs): adapt to current config.
    s0 = client.get("/experiments/exp_001").json()["traffic_split"]
    new_split = 0.3 if abs(s0 - 0.3) > 1e-9 else 0.35
    n_versions = len(client.get("/registry/experiments/exp_001/versions").json())

    # An unchanged publish is a no-op (409).
    assert client.post("/registry/experiments/exp_001/versions", json={}).status_code == 409

    # Changing the traffic split creates the next version and moves the pointer.
    r = client.post("/registry/experiments/exp_001/versions", json={"traffic_split": new_split})
    assert r.status_code == 201
    assert r.json()["version"] == n_versions + 1
    assert abs(r.json()["traffic_split"] - new_split) < 1e-9
    assert abs(client.get("/experiments/exp_001").json()["traffic_split"] - new_split) < 1e-9
    # Restore the original split.
    client.post("/registry/experiments/exp_001/versions", json={"traffic_split": s0})


def test_assignment_lookup_is_deterministic(client):
    a = client.get("/assign/exp_001/user_0000042")
    assert a.status_code == 200
    body = a.json()
    assert body["variant"] in ("control", "treatment")
    assert 0.0 <= body["bucket"] < 1.0
    # Same user+experiment always maps to the same variant.
    assert client.get("/assign/exp_001/user_0000042").json()["variant"] == body["variant"]
    assert client.get("/assign/nope/u1").status_code == 404


def test_user_assignments_across_running_experiments(client):
    r = client.get("/users/user_0000042/assignments")
    assert r.status_code == 200
    body = r.json()
    assert body["user_id"] == "user_0000042"
    assert any(a["experiment_id"] == "exp_001" for a in body["assignments"])


def test_live_metrics_ws(client):
    with client.websocket_connect("/ws/experiments/exp_001/live?delay_ms=0") as ws:
        first = ws.receive_json()
        assert first["type"] == "tick"
        assert first["day"] == 0
        assert "treatment" in first and "control" in first
        # Drain until completion.
        seen_complete = False
        for _ in range(400):
            msg = ws.receive_json()
            if msg["type"] == "complete":
                seen_complete = True
                break
        assert seen_complete
