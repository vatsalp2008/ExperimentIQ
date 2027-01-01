"""Service + pipeline health endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

import analysis
from api.schemas import SRMOut
from db import WarehouseUnavailable, marts_exist, read_conn
from stats_engine import srm

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
def health():
    """Liveness + whether the warehouse is queryable."""
    try:
        ready = marts_exist()
    except WarehouseUnavailable:
        ready = False
    return {"status": "ok", "warehouse_ready": ready}


@router.get("/srm/{experiment_id}", response_model=SRMOut)
def srm_check(experiment_id: str):
    """Sample-ratio-mismatch check — the mandatory experiment pre-check."""
    if not marts_exist():
        raise HTTPException(status_code=503, detail="warehouse not built")
    with read_conn() as con:
        try:
            config = analysis.load_config(con, experiment_id)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        row = con.execute(
            "select "
            "count(*) filter (where variant = 'control'), "
            "count(*) filter (where variant = 'treatment') "
            "from experiment_metrics where experiment_id = ?",
            [experiment_id],
        ).fetchone()
    control_n, treatment_n = (row[0] or 0), (row[1] or 0)
    if control_n + treatment_n == 0:
        raise HTTPException(status_code=404, detail="no assignments for experiment")
    r = srm.check(control_n, treatment_n, expected_split=config.traffic_split)
    return SRMOut(
        is_srm=r.is_srm, chi2_stat=r.chi2_stat, p_value=r.p_value,
        observed_split=r.observed_split, expected_split=r.expected_split,
        control_n=r.control_n, treatment_n=r.treatment_n,
    )
