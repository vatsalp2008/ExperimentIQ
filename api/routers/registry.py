"""Experiment registry: versioned experiment definitions + stateless assignment
lookup. Lets downstream teams query which experiments are running, how a
definition evolved, and what variant a given user is in — the variant is
*computed* on demand via consistent hashing, so no assignment table is needed.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.db import read_conn, write_conn
from api.schemas import (
    AssignmentLookup, ExperimentVersion, UserAssignments, VersionPublish,
)
from assignment_service.hasher import assign_variant, bucket
from registry import CONFIG_FIELDS, record_version

router = APIRouter(tags=["registry"])

_VERSION_COLS = f"experiment_id, version, {', '.join(CONFIG_FIELDS)}, config_hash, created_at"


def _to_version(row: tuple) -> ExperimentVersion:
    fields = dict(zip(ExperimentVersion.model_fields, row, strict=True))
    fields["guardrail_metrics"] = list(fields["guardrail_metrics"] or [])
    return ExperimentVersion(**fields)


def _latest_versions(con, where: str = "", params: list | None = None) -> list[ExperimentVersion]:
    rows = con.execute(
        f"select {_VERSION_COLS} from raw.experiment_versions {where} "
        "qualify row_number() over (partition by experiment_id order by version desc) = 1 "
        "order by experiment_id",
        params or [],
    ).fetchall()
    return [_to_version(r) for r in rows]


# --- Registry: which experiments exist, and their version history ------------
@router.get("/registry/experiments", response_model=list[ExperimentVersion])
def list_registry(status: str | None = None):
    """Current definition of each experiment (optionally filtered by status)."""
    with read_conn() as con:
        current = _latest_versions(con)
    return [v for v in current if status is None or v.status == status]


@router.get("/registry/experiments/{experiment_id}/versions", response_model=list[ExperimentVersion])
def version_history(experiment_id: str):
    with read_conn() as con:
        rows = con.execute(
            f"select {_VERSION_COLS} from raw.experiment_versions "
            "where experiment_id = ? order by version",
            [experiment_id],
        ).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="experiment not found")
    return [_to_version(r) for r in rows]


@router.post("/registry/experiments/{experiment_id}/versions", response_model=ExperimentVersion, status_code=201)
def publish_version(experiment_id: str, payload: VersionPublish):
    """Publish a new version: apply the changed fields to the current definition and
    append it to the history. A change that changes nothing is rejected."""
    changes = payload.model_dump(exclude_none=True)
    with write_conn() as con:
        exists = con.execute(
            "select 1 from raw.experiments where experiment_id = ?", [experiment_id]
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="experiment not found")
        if changes:
            assignments = ", ".join(f"{field} = ?" for field in changes)
            con.execute(
                f"update raw.experiments set {assignments} where experiment_id = ?",
                [*changes.values(), experiment_id],
            )
        if record_version(con, experiment_id) is None:
            raise HTTPException(status_code=409, detail="config unchanged — nothing to publish")
        return _latest_versions(con, "where experiment_id = ?", [experiment_id])[0]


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
