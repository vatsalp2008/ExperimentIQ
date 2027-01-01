"""Metric catalog, power calculator, causal-inference demo, and the SQL Explorer."""
from __future__ import annotations

from contextlib import contextmanager

import duckdb
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import analysis
import benchmark
import query_plan
from api.schemas import (
    BenchmarkOut, CausalOut, InterferenceOut, MetricOut, PlanOut, PowerOut, QueryResult,
    ScenarioOut,
)
from db import marts_exist, read_conn
from simulator import scenarios
from stats_engine import metrics
from stats_engine import power as power_mod

router = APIRouter(tags=["analytics"])

_MAX_ROWS = 1000
_READ_ONLY = {"SELECT", "EXPLAIN", "PRAGMA"}    # SHOW, DESCRIBE, SUMMARIZE are SELECTs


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
    return CausalOut(**vars(res))


@router.get("/interference", response_model=InterferenceOut)
def interference():
    """Cluster-randomization + spillover demonstration (labelled scenarios)."""
    res = analysis.run_interference_demo()
    return InterferenceOut(cluster=res.cluster, spillover=res.spillover)


class QueryRequest(BaseModel):
    sql: str


@contextmanager
def _conn_for(sql: str):
    """A connection to run ``sql`` on, if it is one read-only statement.

    The connection refuses to change anything by itself (see ``db.read_conn``).
    Checking first gives a clearer answer. DuckDB's own errors, such as a typo in
    the query, go to the user as they are.
    """
    if not marts_exist():
        raise HTTPException(status_code=503, detail="warehouse not built")
    try:
        with read_conn() as con:
            statements = con.extract_statements(sql)
            if len(statements) != 1:
                raise HTTPException(status_code=422, detail="write exactly one statement")
            if statements[0].type.name not in _READ_ONLY:
                raise HTTPException(status_code=422, detail="only read-only queries are allowed")
            yield con
    except duckdb.Error as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/query", response_model=QueryResult)
def run_query(req: QueryRequest):
    """Run one read-only statement against the warehouse (SQL Explorer panel)."""
    with _conn_for(req.sql) as con:
        cur = con.execute(req.sql)
        columns = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(_MAX_ROWS + 1)     # DuckDB computes no more than it has to

    truncated = len(rows) > _MAX_ROWS
    rows = rows[:_MAX_ROWS]
    # JSON-safe: stringify anything that isn't a primitive (dates, decimals).
    safe = [[_json_safe(v) for v in row] for row in rows]
    return QueryResult(columns=columns, rows=safe, row_count=len(safe), truncated=truncated)


@router.post("/query/explain", response_model=PlanOut)
def explain_query(req: QueryRequest):
    """Run one read-only statement and report what DuckDB did, step by step."""
    with _conn_for(req.sql) as con:
        try:
            return query_plan.explain(con, req.sql)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))


@router.get("/benchmark/{experiment_id}", response_model=BenchmarkOut)
def compare_raw_with_mart(experiment_id: str):
    """Time the same question on raw events and on the dbt mart."""
    if not marts_exist():
        raise HTTPException(status_code=503, detail="warehouse not built")
    with read_conn() as con:
        try:
            return benchmark.run(con, experiment_id)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))


def _json_safe(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    return str(v)
