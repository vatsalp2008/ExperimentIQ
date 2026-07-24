"""Statistical results endpoint. Reuses the analysis orchestration layer."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

import analysis
from api.db import marts_exist
from api.schemas import ResultsOut, results_to_schema

router = APIRouter(prefix="/results", tags=["results"])


@router.get("/{experiment_id}", response_model=ResultsOut)
def get_results(experiment_id: str):
    if not marts_exist():
        raise HTTPException(
            status_code=503,
            detail="warehouse not built — run `make seed && make dbt-build`",
        )
    try:
        result = analysis.analyze_experiment(experiment_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return results_to_schema(result)
