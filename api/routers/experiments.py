"""Experiment CRUD + lifecycle endpoints."""
from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

import event_import
import experiment_data
import tracking
from api.schemas import (
    DataLoadedOut, DataRequest, ExperimentCreate, ExperimentOut, TimeseriesPoint,
)
from assignment_service.eligibility import Targeting
from db import marts_exist, read_conn
from dbt_build import DbtBuildError
from registry import experiment_change, record_version
from stats_engine import metrics

router = APIRouter(prefix="/experiments", tags=["experiments"])

_COLUMNS = (
    "experiment_id, name, hypothesis, primary_metric, guardrail_metrics, "
    "traffic_split, min_effect, start_date, end_date, status, targeting"
)
_SELECT = (
    f"select {_COLUMNS}, (select count(*) from raw.assignments a "
    "where a.experiment_id = e.experiment_id) from raw.experiments e"
)


def _row_to_out(row) -> ExperimentOut:
    return ExperimentOut(
        experiment_id=row[0],
        name=row[1],
        hypothesis=row[2],
        primary_metric=row[3],
        guardrail_metrics=list(row[4]) if row[4] is not None else [],
        traffic_split=row[5],
        min_effect=row[6],
        start_date=row[7],
        end_date=row[8],
        status=row[9],
        targeting=Targeting.from_json(row[10]),
        assigned_users=row[11],
    )


@router.get("", response_model=list[ExperimentOut])
def list_experiments():
    with read_conn() as con:
        rows = con.execute(f"{_SELECT} order by experiment_id").fetchall()
    return [_row_to_out(r) for r in rows]


@router.get("/{experiment_id}", response_model=ExperimentOut)
def get_experiment(experiment_id: str):
    with read_conn() as con:
        row = con.execute(f"{_SELECT} where experiment_id = ?", [experiment_id]).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="experiment not found")
    return _row_to_out(row)


@router.post("", response_model=ExperimentOut, status_code=201)
def create_experiment(payload: ExperimentCreate):
    with experiment_change(payload.experiment_id) as con:
        exists = con.execute(
            "select 1 from raw.experiments where experiment_id = ?",
            [payload.experiment_id],
        ).fetchone()
        if exists:
            raise HTTPException(status_code=409, detail="experiment_id already exists")
        con.execute(
            f"insert into raw.experiments ({_COLUMNS}) values (?,?,?,?,?,?,?,?,?,?,?)",
            [
                payload.experiment_id, payload.name, payload.hypothesis,
                payload.primary_metric, payload.guardrail_metrics,
                payload.traffic_split, payload.min_effect,
                payload.start_date, payload.end_date, "draft", payload.targeting.to_json(),
            ],
        )
        record_version(con, payload.experiment_id)
    return get_experiment(payload.experiment_id)


@router.get("/{experiment_id}/timeseries", response_model=list[TimeseriesPoint])
def get_timeseries(experiment_id: str):
    """Daily metric values per variant (for novelty + balance-over-time charts)."""
    if not marts_exist():
        raise HTTPException(status_code=503, detail="warehouse not built")
    with read_conn() as con:
        rows = con.execute(
            "select variant, cast(event_date as varchar), active_users, "
            f"{', '.join(metrics.CATALOG)} "
            "from metric_timeseries where experiment_id = ? order by event_date, variant",
            [experiment_id],
        ).fetchall()
    return [
        TimeseriesPoint(
            variant=variant, event_date=event_date, active_users=active_users,
            **dict(zip(metrics.CATALOG, values, strict=True)),
        )
        for variant, event_date, active_users, *values in rows
    ]


# Has to come before the route below, which would match this path as well.
@router.post("/{experiment_id}/data", response_model=DataLoadedOut, status_code=201)
def generate_data(experiment_id: str, payload: DataRequest, after_answering: BackgroundTasks):
    """Simulate users and events for an experiment, then rebuild the dbt models.

    Takes several seconds. Requests that read the warehouse meanwhile wait for it.
    """
    get_experiment(experiment_id)          # 404 if there is no such experiment
    try:
        loaded = experiment_data.generate(experiment_id, **payload.model_dump())
    except experiment_data.DataExistsError as e:
        raise HTTPException(status_code=409, detail=f"{e}; set 'replace' to start over")
    except ValueError as e:                # a scenario these metrics can't show
        raise HTTPException(status_code=422, detail=str(e))
    except DbtBuildError as e:
        raise HTTPException(status_code=500, detail=f"The dbt build failed: {e}")
    after_answering.add_task(
        tracking.record, experiment_id, f"generated data: {loaded.scenario.name}"
    )
    return DataLoadedOut(
        experiment_id=loaded.experiment_id, scenario=loaded.scenario.name,
        n_users=loaded.n_users, n_events=loaded.n_events,
        start_date=loaded.start_date, end_date=loaded.end_date,
    )


@contextmanager
def _on_disk(*uploads: UploadFile | None):
    """The files under their own names, for as long as they are needed."""
    with TemporaryDirectory(prefix="experimentiq-upload-") as folder:
        paths = []
        for i, upload in enumerate(uploads):
            if upload is None:
                continue
            path = Path(folder, str(i), Path(upload.filename or "").name.strip(".") or "file")
            path.parent.mkdir()
            with path.open("wb") as file:
                shutil.copyfileobj(upload.file, file)
            paths.append(path)
        yield paths


@router.post("/{experiment_id}/import", response_model=event_import.ImportReport)
def import_events(
    experiment_id: str, after_answering: BackgroundTasks,
    events: UploadFile, assignments: UploadFile | None = None,
    options: Annotated[str, Form(description="ImportOptions as JSON")] = "{}",
    dry_run: Annotated[bool, Form()] = True,
):
    """Check a file with real events (CSV, Parquet or JSON). Without ``dry_run``, also
    import it and rebuild the dbt models. ``assignments`` is a second file that says who is
    in which group, for when the events don't.
    """
    get_experiment(experiment_id)          # 404 if there is no such experiment
    try:
        chosen = event_import.ImportOptions.model_validate_json(options)
    except ValidationError as e:
        raise RequestValidationError(e.errors())
    run = event_import.check if dry_run else event_import.import_data
    try:
        with _on_disk(events, assignments) as paths:
            report = run(experiment_id, *paths, options=chosen)
    except experiment_data.DataExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:                # the file, or what is in it
        raise HTTPException(status_code=422, detail=str(e))
    except DbtBuildError as e:
        raise HTTPException(status_code=500, detail=f"The dbt build failed: {e}")
    if report.saved:
        after_answering.add_task(tracking.record, experiment_id, f"imported {events.filename}")
    return report


_TRANSITIONS = {"start": "running", "stop": "stopped", "archive": "archived"}


@router.post("/{experiment_id}/{action}", response_model=ExperimentOut)
def transition(experiment_id: str, action: str, after_answering: BackgroundTasks):
    if action not in _TRANSITIONS:
        raise HTTPException(status_code=400, detail=f"unknown action '{action}'")
    with experiment_change(experiment_id) as con:
        found = con.execute(
            "select 1 from raw.experiments where experiment_id = ?", [experiment_id]
        ).fetchone()
        if not found:
            raise HTTPException(status_code=404, detail="experiment not found")
        con.execute(
            "update raw.experiments set status = ? where experiment_id = ?",
            [_TRANSITIONS[action], experiment_id],
        )
        record_version(con, experiment_id)
    if action == "stop":
        after_answering.add_task(tracking.record, experiment_id, "stopped")
    return get_experiment(experiment_id)
