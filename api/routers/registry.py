"""Experiment registry: versioned experiment definitions + stateless assignment
lookup. Lets downstream teams query which experiments are running, how a
definition evolved, and what variant a given user is in — the variant is
*computed* on demand via consistent hashing, so no assignment table is needed.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

from api.db import read_conn, write_conn
from api.schemas import (
    AssignmentLookup, ExperimentVersion, UserAssignments, VersionPublish,
)
from assignment_service.hasher import assign_variant, bucket
from registry import config_hash

router = APIRouter(tags=["registry"])

_EXP_COLS = (
    "experiment_id, name, hypothesis, primary_metric, guardrail_metrics, "
    "traffic_split, min_effect, status"
)


# --- Registry: which experiments exist, and their version history ------------
@router.get("/registry/experiments", response_model=list[ExperimentVersion])
def list_registry(status: str | None = None):
    """Current definition of each experiment (optionally filtered by status)."""
    sql = f"select {_EXP_COLS} from raw.experiments"
    params: list = []
    if status:
        sql += " where status = ?"
        params.append(status)
    sql += " order by experiment_id"
    with read_conn() as con:
        rows = con.execute(sql, params).fetchall()
        versions = {
            r[0]: r[1]
            for r in con.execute(
                "select experiment_id, max(version) from raw.experiment_versions group by 1"
            ).fetchall()
        }
    return [
        ExperimentVersion(
            experiment_id=r[0], name=r[1], hypothesis=r[2], primary_metric=r[3],
            guardrail_metrics=list(r[4] or []), traffic_split=r[5], min_effect=r[6],
            status=r[7], version=int(versions.get(r[0], 1)),
            config_hash=config_hash(
                r[1] or "", r[2] or "", r[3] or "", list(r[4] or []), r[5], r[6], r[7]
            ),
        )
        for r in rows
    ]


@router.get("/registry/experiments/{experiment_id}/versions", response_model=list[ExperimentVersion])
def version_history(experiment_id: str):
    with read_conn() as con:
        rows = con.execute(
            "select experiment_id, version, name, hypothesis, primary_metric, "
            "guardrail_metrics, traffic_split, min_effect, status, config_hash, created_at "
            "from raw.experiment_versions where experiment_id = ? order by version",
            [experiment_id],
        ).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="experiment has no versions")
    return [
        ExperimentVersion(
            experiment_id=r[0], version=r[1], name=r[2], hypothesis=r[3],
            primary_metric=r[4], guardrail_metrics=list(r[5] or []),
            traffic_split=r[6], min_effect=r[7], status=r[8], config_hash=r[9],
            created_at=r[10],
        )
        for r in rows
    ]


@router.post("/registry/experiments/{experiment_id}/versions", response_model=ExperimentVersion, status_code=201)
def publish_version(experiment_id: str, payload: VersionPublish):
    """Publish a new version: apply the changed fields, append to history, and
    move the 'current' pointer. A no-op change (same config hash) is rejected."""
    with write_conn() as con:
        cur = con.execute(
            f"select {_EXP_COLS} from raw.experiments where experiment_id = ?",
            [experiment_id],
        ).fetchone()
        if cur is None:
            raise HTTPException(status_code=404, detail="experiment not found")

        merged = {
            "name": payload.name if payload.name is not None else cur[1],
            "hypothesis": payload.hypothesis if payload.hypothesis is not None else cur[2],
            "primary_metric": payload.primary_metric if payload.primary_metric is not None else cur[3],
            "guardrail_metrics": payload.guardrail_metrics if payload.guardrail_metrics is not None else list(cur[4] or []),
            "traffic_split": payload.traffic_split if payload.traffic_split is not None else cur[5],
            "min_effect": payload.min_effect if payload.min_effect is not None else cur[6],
            "status": payload.status if payload.status is not None else cur[7],
        }
        new_hash = config_hash(
            merged["name"], merged["hypothesis"] or "", merged["primary_metric"] or "",
            merged["guardrail_metrics"], merged["traffic_split"], merged["min_effect"],
            merged["status"],
        )
        latest_hash, latest_version = con.execute(
            "select config_hash, version from raw.experiment_versions "
            "where experiment_id = ? order by version desc limit 1",
            [experiment_id],
        ).fetchone() or (None, 0)
        if new_hash == latest_hash:
            raise HTTPException(status_code=409, detail="config unchanged — nothing to publish")

        new_version = int(latest_version) + 1
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        con.execute(
            "insert into raw.experiment_versions values (?,?,?,?,?,?,?,?,?,?,?)",
            [
                experiment_id, new_version, merged["name"], merged["hypothesis"],
                merged["primary_metric"], merged["guardrail_metrics"],
                merged["traffic_split"], merged["min_effect"], merged["status"],
                new_hash, now,
            ],
        )
        # Move the current pointer.
        con.execute(
            "update raw.experiments set name=?, hypothesis=?, primary_metric=?, "
            "guardrail_metrics=?, traffic_split=?, min_effect=?, status=? "
            "where experiment_id=?",
            [
                merged["name"], merged["hypothesis"], merged["primary_metric"],
                merged["guardrail_metrics"], merged["traffic_split"],
                merged["min_effect"], merged["status"], experiment_id,
            ],
        )
    return ExperimentVersion(
        experiment_id=experiment_id, version=new_version, config_hash=new_hash,
        created_at=now, **merged,
    )


# --- Stateless assignment lookup ---------------------------------------------
def _lookup(experiment_id: str, user_id: str, traffic_split: float) -> AssignmentLookup:
    return AssignmentLookup(
        experiment_id=experiment_id,
        user_id=user_id,
        variant=assign_variant(experiment_id, user_id, traffic_split),
        bucket=round(bucket(experiment_id, user_id), 6),
        traffic_split=traffic_split,
        eligible=True,
    )


@router.get("/assign/{experiment_id}/{user_id}", response_model=AssignmentLookup)
def assign(experiment_id: str, user_id: str):
    """Which variant is this user in? Computed via consistent hashing — the same
    (experiment, user) always maps to the same variant, no storage required."""
    with read_conn() as con:
        row = con.execute(
            "select traffic_split from raw.experiments where experiment_id = ?",
            [experiment_id],
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="experiment not found")
    return _lookup(experiment_id, user_id, row[0])


@router.get("/users/{user_id}/assignments", response_model=UserAssignments)
def user_assignments(user_id: str):
    """Every running experiment this user is in, with their variant."""
    with read_conn() as con:
        rows = con.execute(
            "select experiment_id, traffic_split from raw.experiments where status = 'running' order by experiment_id"
        ).fetchall()
    return UserAssignments(
        user_id=user_id,
        assignments=[_lookup(eid, user_id, split) for eid, split in rows],
    )
