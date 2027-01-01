"""Readouts are kept as runs in MLflow. If it is missing or broken, nobody notices.

Most tests need the MLflow server that `make up` starts.
"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import analysis
import cli
import db
import experiment_data
import tracking
from simulator import scenarios


@pytest.fixture
def api(warehouse_copy):
    from api.main import app

    return TestClient(app)


@pytest.fixture
def no_mlflow(monkeypatch):
    monkeypatch.setattr(tracking, "MLFLOW_URL", "http://127.0.0.1:1")


@pytest.fixture
def serve(monkeypatch):
    """A server in MLflow's place that answers /health with ``health`` and everything
    else with an error."""
    servers = []

    def start(health: bytes):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                is_health = self.path == "/health"
                self.send_response(200 if is_health else 500)
                self.end_headers()
                self.wfile.write(health if is_health else b"{}")

            do_POST = do_GET

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setattr(tracking, "MLFLOW_URL", f"http://127.0.0.1:{server.server_port}")

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _runs(mlflow, experiment_id="exp_001"):
    """Newest first."""
    found = mlflow.get_experiment_by_name(f"{tracking._FOLDER}/{experiment_id}")
    return mlflow.search_runs([found.experiment_id]) if found else []


def _version(api) -> int:
    """Other tests publish versions as well, so it is not always the first."""
    return api.get("/registry/experiments/exp_001/versions").json()[-1]["version"]


# --- What a run holds ---------------------------------------------------------
def test_a_run_holds_the_whole_readout(mlflow, api, tmp_path):
    url = tracking.record("exp_001", "a test")
    [run] = _runs(mlflow)
    assert url.endswith(f"/runs/{run.info.run_id}") and run.info.status == "FINISHED"

    readout = api.get("/results/exp_001").json()
    file = mlflow.download_artifacts(run.info.run_id, "readout.json", str(tmp_path))
    assert json.load(open(file)) == readout

    decision, tags = readout["decision"], run.data.tags
    assert run.info.run_name == decision["verdict"].replace("_", " ")
    assert (tags["verdict"], tags["mlflow.source.name"]) == (decision["verdict"], "a test")
    for text in [decision["reason"], *(c["detail"] for c in decision["checks"])]:
        assert text in tags["mlflow.note.content"]

    numbers = run.data.metrics
    assert numbers["users/control"] == readout["n_control"]
    assert numbers["checks/power"] == readout["power"]["achieved_power"]
    for m in readout["metrics"]:
        assert numbers[f"{m['name']}/estimate"] == m["test"]["estimate"]
        assert numbers[f"{m['name']}/ci_upper"] == m["test"]["ci_upper"]
        assert numbers[f"{m['name']}/adjusted_p_value"] == m["adjusted_p_value"]

    settings, definition = run.data.params, api.get("/experiments/exp_001").json()
    assert settings["guardrail_metrics"] == ", ".join(definition["guardrail_metrics"])
    for name in ("name", "primary_metric", "traffic_split", "min_effect", "status"):
        assert settings[name] == str(definition[name])
    assert settings["version"] == str(_version(api))


def test_an_experiment_deleted_in_mlflow_comes_back(mlflow, warehouse):
    assert tracking.record("exp_001", "first")
    mlflow.delete_experiment(_runs(mlflow)[0].info.experiment_id)
    assert tracking.record("exp_001", "second")
    assert [r.data.tags["mlflow.source.name"] for r in _runs(mlflow)] == ["second", "first"]


def test_two_first_readouts_at_once_are_both_kept(mlflow, warehouse, monkeypatch):
    """Regression: both created the experiment in MLflow, and the second one failed."""
    both_have_looked = threading.Barrier(2)
    look = type(mlflow).get_experiment_by_name

    def look_together(client, name):
        found = look(client, name)
        if found is None:
            both_have_looked.wait(timeout=10)
        return found

    monkeypatch.setattr(type(mlflow), "get_experiment_by_name", look_together)
    with ThreadPoolExecutor(2) as pool:
        urls = list(pool.map(lambda _: tracking.record("exp_001", "a test"), range(2)))
    assert None not in urls and len(_runs(mlflow)) == 2


def test_a_number_that_does_not_exist_is_left_out(mlflow, make_experiment, monkeypatch):
    make_experiment(n_users=400, days=3)
    analyze = analysis.analyze_experiment

    def without_power(experiment_id):
        result = analyze(experiment_id)
        result.power, result.always_valid_p = None, float("nan")
        return result

    monkeypatch.setattr(analysis, "analyze_experiment", without_power)
    assert tracking.record("exp_test", "a test")
    [run] = _runs(mlflow, "exp_test")
    assert "checks/srm_p_value" in run.data.metrics
    assert not {"checks/power", "checks/always_valid_p_value"} & set(run.data.metrics)


# --- When a readout is recorded -----------------------------------------------
def test_stopping_an_experiment_records_how_it_ended(mlflow, api):
    version = _version(api)
    for action in ("stop", "start", "archive"):
        assert api.post(f"/experiments/exp_001/{action}").status_code == 200
    [run] = _runs(mlflow)
    assert run.data.tags["mlflow.source.name"] == "stopped"
    assert run.data.params["status"] == "stopped"
    assert run.data.params["version"] == str(version + 1)


def test_the_command_line_records_what_it_prints(mlflow, warehouse, monkeypatch):
    times, analyze = [], analysis.analyze_experiment
    monkeypatch.setattr(analysis, "analyze_experiment", lambda e: times.append(e) or analyze(e))
    result = CliRunner().invoke(cli.app, ["run-experiment"])
    [run] = _runs(mlflow)
    assert result.exit_code == 0 and run.info.run_id in result.output
    assert run.data.tags["mlflow.source.name"] == "run-experiment"
    assert len(times) == 1              # the readout on the screen, not another one


@pytest.mark.parametrize("through", ["api", "cli"])
def test_generated_data_is_recorded(through, mlflow, api, monkeypatch):
    def generate(experiment_id, *_, **__):
        today = datetime(2026, 6, 1)
        return experiment_data.LoadedData(
            experiment_id, scenarios.get("fading"), 1_000, 1, today, today
        )

    monkeypatch.setattr(experiment_data, "generate", generate)      # the demo has data already
    if through == "api":
        assert api.post("/experiments/exp_001/data", json={}).status_code == 201
    else:
        assert CliRunner().invoke(cli.app, ["generate-data", "exp_001"]).exit_code == 0
    assert [r.data.tags["mlflow.source.name"] for r in _runs(mlflow)] == ["generated data: fading"]


def test_an_experiment_without_results_leaves_no_run(mlflow, api):
    api.post("/experiments", json={"experiment_id": "no_events", "name": "T"})
    assert api.post("/experiments/no_events/stop").status_code == 200
    with db.write_conn() as con:
        con.execute("drop table experiment_metrics")        # the models were never built
    assert api.post("/experiments/exp_001/stop").status_code == 200
    assert not _runs(mlflow, "no_events") and not _runs(mlflow)


# --- Without MLflow, or with a broken one -------------------------------------
def test_without_mlflow_everything_else_works(no_mlflow, api):
    assert tracking.record("exp_001", "a test") is None
    result = CliRunner().invoke(cli.app, ["run-experiment"])
    assert result.exit_code == 0 and "MLflow" not in result.output
    assert api.post("/experiments/exp_001/stop").json()["status"] == "stopped"


def test_a_failing_mlflow_is_a_warning_and_no_more(serve, api, caplog):
    serve(health=b"OK")
    assert api.post("/experiments/exp_001/stop").json()["status"] == "stopped"
    assert "The readout of exp_001 was not recorded" in caplog.text


def test_another_program_on_the_port_is_left_alone(serve, warehouse, caplog):
    serve(health=b"<html>Hello</html>")
    assert tracking.record("exp_001", "a test") is None
    assert not caplog.text
