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
            SimConfig, build_assignments, build_experiment_row, generate_events,
        )
        from simulator.sink import DuckDBSink
        from simulator.user_profiles import generate_covariates, generate_users

        cfg = SimConfig(n_users=3000, n_days=14)
        users = generate_users(cfg.n_users)
        sink = DuckDBSink(reset=True)
        sink.write("experiments", build_experiment_row(cfg))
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

    assert client.get("/results/nope").status_code == 404


def test_srm_health(client):
    r = client.get("/health/srm/exp_001")
    assert r.status_code == 200
    assert r.json()["is_srm"] is False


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
