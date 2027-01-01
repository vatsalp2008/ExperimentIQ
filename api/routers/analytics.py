"""Metric catalog, power calculator, causal-inference demo, and read-only SQL."""
from __future__ import annotations

import duckdb
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import analysis
from api.schemas import (
    CausalOut, InterferenceOut, MetricOut, PowerOut, QueryResult, ScenarioOut,
)
from db import marts_exist, read_conn
from simulator import scenarios
from stats_engine import metrics
from stats_engine import power as power_mod

router = APIRouter(tags=["analytics"])

_MAX_ROWS = 1000
_ALLOWED_PREFIXES = ("select", "with", "explain", "show", "describe", "pragma", "summarize")


@router.get("/meta/metrics", response_model=list[MetricOut])
def list_metrics():
    """Every metric an experiment can use as its primary metric or a guardrail."""
    return [
        MetricOut(name=m.name, label=m.label, description=m.description)
        for m in metrics.CATALOG.values()
    ]


@router.get("/meta/scenarios", response_model=list[ScenarioOut])
def list_scenarios():
    """What the simulator can do to an experiment's users, and the right verdict."""
    return [
        ScenarioOut(
            name=s.name, label=s.label, description=s.description,
            expected_verdict=s.expected_verdict,
        )
        for s in scenarios.SCENARIOS.values()
    ]


@router.get("/meta/power", response_model=PowerOut)
def power(
    baseline_rate: float = 0.05,
    mde: float = 0.01,
    alpha: float = 0.05,
    power: float = 0.80,
    daily_traffic_per_variant: int = 5000,
):
    try:
        r = power_mod.calculate_sample_size(
            baseline_rate, mde, alpha, power,
            daily_traffic_per_variant=daily_traffic_per_variant,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return PowerOut(
        baseline_rate=r.baseline_rate, mde=r.mde, alpha=r.alpha, power=r.power,
        n_per_variant=r.n_per_variant, total_n=r.total_n,
        estimated_days_to_significance=r.estimated_days_to_significance,
    )


@router.get("/causal/{experiment_id}", response_model=CausalOut)
def causal(experiment_id: str):
    if not marts_exist():
        raise HTTPException(status_code=503, detail="warehouse not built")
    try:
        res = analysis.run_causal_demo(experiment_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return CausalOut(did=res.did, psm=res.psm, synthetic_control=res.synthetic_control)


@router.get("/interference", response_model=InterferenceOut)
def interference():
    """Cluster-randomization + spillover demonstration (labelled scenarios)."""
    res = analysis.run_interference_demo()
    return InterferenceOut(cluster=res.cluster, spillover=res.spillover)


class QueryRequest(BaseModel):
    sql: str


@router.post("/query", response_model=QueryResult)
def run_query(req: QueryRequest):
    """Run a READ-ONLY SQL query against the warehouse (SQL Explorer panel).

    Two layers of protection: the statement must start with a read-only keyword,
    and the connection is opened read-only so any mutation errors at the engine.
    """
    if not marts_exist():
        raise HTTPException(status_code=503, detail="warehouse not built")
    sql = req.sql.strip().rstrip(";")
    if not sql:
        raise HTTPException(status_code=422, detail="empty query")
    if ";" in sql:
        raise HTTPException(status_code=422, detail="only a single statement is allowed")
    if not sql.lower().startswith(_ALLOWED_PREFIXES):
        raise HTTPException(status_code=422, detail="only read-only queries are allowed")

    try:
        with read_conn() as con:
            cur = con.execute(f"select * from ({sql}) limit {_MAX_ROWS + 1}") \
                if sql.lower().startswith(("select", "with")) else con.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
    except duckdb.Error as e:
        raise HTTPException(status_code=400, detail=str(e))

    truncated = len(rows) > _MAX_ROWS
    rows = rows[:_MAX_ROWS]
    # JSON-safe: stringify anything that isn't a primitive (dates, decimals).
    safe = [[_json_safe(v) for v in row] for row in rows]
    return QueryResult(columns=columns, rows=safe, row_count=len(safe), truncated=truncated)


def _json_safe(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    return str(v)
