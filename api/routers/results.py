"""Statistical results endpoint. Reuses the analysis orchestration layer."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

import analysis
from api.schemas import DayOut, LookOut, ResultsOut, SequentialOut, results_to_schema
from db import marts_exist

router = APIRouter(prefix="/results", tags=["results"])


def _read(analyze, experiment_id: str):
    """Run an analysis; no marts is a 503 and no data for the experiment a 404."""
    if not marts_exist():
        raise HTTPException(
            status_code=503,
            detail="warehouse not built — run `make seed && make dbt-build`",
        )
    try:
        return analyze(experiment_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{experiment_id}", response_model=ResultsOut)
def get_results(experiment_id: str):
    return results_to_schema(_read(analysis.analyze_experiment, experiment_id))


@router.get("/{experiment_id}/sequential", response_model=SequentialOut)
def get_sequential(experiment_id: str):
    """The primary metric day by day, against the planned O'Brien-Fleming looks."""
    r = _read(analysis.sequential_readout, experiment_id)
    return SequentialOut(
        metric=r.metric.name, alpha=r.alpha,
        days=[DayOut(**vars(d)) for d in r.days],
        looks=[LookOut(**vars(look), crossed=look.crossed) for look in r.looks],
        peeking_stop=r.peeking_stop, planned_stop=r.planned_stop,
        always_valid_stop=r.always_valid_stop,
    )
