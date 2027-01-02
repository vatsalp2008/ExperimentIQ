"""Service + pipeline health endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

import analysis
from api.schemas import LateArrivalsOut, LateDayOut, LateGroupOut, SRMOut
from db import WarehouseUnavailable, last_build, marts_exist, read_conn
from stats_engine import srm

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
def health():
    """Liveness, whether the warehouse is queryable, and how old its results are."""
    try:
        ready = marts_exist()
        built_at = last_build() if ready else None
    except WarehouseUnavailable:
        ready, built_at = False, None
    return {"status": "ok", "warehouse_ready": ready, "built_at": built_at}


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
        raise HTTPException(status_code=404, detail=str(analysis.NoEvents(experiment_id)))
    r = srm.check(control_n, treatment_n, expected_split=config.traffic_split)
    return SRMOut(
        is_srm=r.is_srm, chi2_stat=r.chi2_stat, p_value=r.p_value,
        observed_split=r.observed_split, expected_split=r.expected_split,
        control_n=r.control_n, treatment_n=r.treatment_n,
    )


@router.get("/late/{experiment_id}", response_model=LateArrivalsOut)
def late_arrivals(experiment_id: str):
    """How many events took more than a day to arrive, per group and per day."""
    if not marts_exist():
        raise HTTPException(status_code=503, detail="warehouse not built")
    with read_conn() as con:
        rows = con.execute(
            "select event_date, variant, total_events, late_events, slowest_hours "
            "from int_late_arrivals where experiment_id = ? order by event_date, variant",
            [experiment_id],
        ).fetchall()
    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"no arrival times are known for the events of experiment '{experiment_id}'",
        )

    totals: dict[str, list[int]] = {}
    for _, variant, total, late, _ in rows:
        group = totals.setdefault(variant, [0, 0])
        group[0] += total
        group[1] += late
    return LateArrivalsOut(
        slowest_hours=max(row[4] for row in rows),
        groups=[
            LateGroupOut(variant=v, total_events=n, late_events=late, late_rate=late / n)
            for v, (n, late) in sorted(totals.items())
        ],
        days=[
            LateDayOut(date=day, variant=v, total_events=n, late_events=late, late_rate=late / n)
            for day, v, n, late, _ in rows
        ],
    )
