"""Keeps readouts as runs in MLflow (http://localhost:5001).

Results are computed from the current tables whenever somebody asks. Once the data has
changed, nobody can tell any more what an experiment looked like when it was stopped. So
a readout is recorded when the command line prints one, when data was generated, and when
an experiment is stopped.

An experiment here is an experiment in MLflow, and each of its readouts is a run. MLflow
is optional: if it is not running or fails, nothing is recorded and all else goes on.
"""
from __future__ import annotations

import logging
import math
import os
from http.client import HTTPException
from urllib.request import urlopen

import analysis
from api.schemas import ResultsOut, results_to_schema
from config import MLFLOW_URL
from db import WarehouseUnavailable, marts_exist, read_conn

_FOLDER = "ExperimentIQ"        # before every name, for a server that others use as well
_CLIENT_OPTIONS = {
    "MLFLOW_DISABLE_TELEMETRY": "true",                 # it reports its use to its makers
    "MLFLOW_SUPPRESS_PRINTING_URL_TO_STDOUT": "true",   # the command line does that itself
    "MLFLOW_HTTP_REQUEST_MAX_RETRIES": "1",             # by default it tries for minutes
    "MLFLOW_HTTP_REQUEST_TIMEOUT": "5",
}
_MARKS = {"pass": "✓", "warn": "!", "fail": "✗"}

_log = logging.getLogger(__name__)


def record(
    experiment_id: str, source: str, result: analysis.AnalysisResult | None = None
) -> str | None:
    """Record the experiment's readout. Returns its address in MLflow, or None if MLflow
    is not there or there is nothing to record.

    ``source`` says what it was recorded for. ``result`` is for callers who have just
    analyzed the experiment.
    """
    if not _is_up():
        return None
    mlflow = _load_mlflow()
    try:
        if result is None:
            if not marts_exist():
                return None
            result = analysis.analyze_experiment(experiment_id)
        return _store(mlflow, results_to_schema(result), source)
    except analysis.NotAnalysable:
        return None
    except (mlflow.MlflowException, WarehouseUnavailable) as e:
        _log.warning("The readout of %s was not recorded: %s", experiment_id, e)
        return None


def _is_up() -> bool:
    """Is MLflow there, and not some other program on its port?"""
    if not MLFLOW_URL:
        return False
    try:
        with urlopen(f"{MLFLOW_URL}/health", timeout=1) as response:
            return response.read() == b"OK"
    except (OSError, HTTPException):
        return False


def _load_mlflow():
    """Only when it is needed, because it takes a second. It reads its options then."""
    for name, value in _CLIENT_OPTIONS.items():
        os.environ.setdefault(name, value)
    import mlflow

    return mlflow


def _store(mlflow, readout: ResultsOut, source: str) -> str:
    client = mlflow.MlflowClient(MLFLOW_URL)
    decision = readout.decision
    checks = "\n".join(f"- {_MARKS[c.status]} {c.label}: {c.detail}" for c in decision.checks)
    run = client.create_run(
        _experiment(mlflow, client, readout.experiment_id),
        run_name=decision.verdict.replace("_", " "),
        tags={
            "verdict": decision.verdict,
            "mlflow.source.name": source,
            "mlflow.note.content": f"{decision.reason}\n\n{checks}",    # the run's description
        },
    )
    run_id, now = run.info.run_id, run.info.start_time
    client.log_batch(
        run_id,
        params=[mlflow.entities.Param(k, v) for k, v in _settings(readout.experiment_id).items()],
        metrics=[mlflow.entities.Metric(k, v, now, 0) for k, v in _numbers(readout).items()],
    )
    client.log_dict(run_id, readout.model_dump(mode="json"), "readout.json")
    client.set_terminated(run_id)
    return f"{MLFLOW_URL}/#/experiments/{run.info.experiment_id}/runs/{run_id}"


def _experiment(mlflow, client, experiment_id: str) -> str:
    """The id that MLflow gave to this experiment."""
    name = f"{_FOLDER}/{experiment_id}"
    found = client.get_experiment_by_name(name)
    if found is None:
        try:
            return client.create_experiment(name)
        except mlflow.MlflowException as e:
            if e.error_code != "RESOURCE_ALREADY_EXISTS":
                raise
            found = client.get_experiment_by_name(name)     # another readout was faster
    if found.lifecycle_stage == "deleted":      # somebody did that in MLflow
        client.restore_experiment(found.experiment_id)
    return found.experiment_id


def _settings(experiment_id: str) -> dict[str, str]:
    with read_conn() as con:
        found = con.execute(
            "select e.*, (select max(version) from raw.experiment_versions v "
            "where v.experiment_id = e.experiment_id) as version "
            "from raw.experiments e where experiment_id = ?",
            [experiment_id],
        )
        row = zip([column[0] for column in found.description], found.fetchone(), strict=True)
    return {
        name: ", ".join(value) if isinstance(value, list) else str(value)
        for name, value in row if value not in (None, "", [])
    }


def _numbers(readout: ResultsOut) -> dict[str, float]:
    """What is worth comparing between readouts. MLflow groups them by the part before
    the slash."""
    numbers = {
        "users/control": readout.n_control,
        "users/treatment": readout.n_treatment,
        "checks/srm_p_value": readout.srm.p_value,
        "checks/power": readout.power and readout.power.achieved_power,
        "checks/novelty_p_value": readout.novelty and readout.novelty.p_value,
        "checks/always_valid_p_value": readout.always_valid_p,
        "checks/prob_treatment_better": readout.bayesian.prob_treatment_better,
    }
    for m in readout.metrics:
        numbers |= {
            f"{m.name}/relative_change": m.relative_change,
            f"{m.name}/estimate": m.test.estimate,
            f"{m.name}/ci_lower": m.test.ci_lower,
            f"{m.name}/ci_upper": m.test.ci_upper,
            f"{m.name}/adjusted_p_value": m.adjusted_p_value,
        }
    return {k: v for k, v in numbers.items() if v is not None and math.isfinite(v)}
