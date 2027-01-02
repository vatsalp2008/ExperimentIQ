"""Experiment registry: versioned experiment definitions + assignment lookup. Lets
downstream teams query which experiments are running, how a definition evolved, and
what variant a given user is in.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException

from api.schemas import (
    AssignmentLookup, ExperimentVersion, UserAssignments, VersionPublish,
)
from assignment_service.eligibility import Eligibility, Targeting, UserAttributes
from assignment_service.hasher import assign_variant, bucket
from db import read_conn
from registry import CONFIG_FIELDS, experiment_change, record_version

router = APIRouter(tags=["registry"])

_VERSION_COLS = f"experiment_id, version, {', '.join(CONFIG_FIELDS)}, config_hash, created_at"


def _to_version(row: tuple) -> ExperimentVersion:
    fields = dict(zip(ExperimentVersion.model_fields, row, strict=True))
    fields["guardrail_metrics"] = list(fields["guardrail_metrics"] or [])
    fields["targeting"] = Targeting.from_json(fields["targeting"])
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
    if payload.targeting is not None:
        changes["targeting"] = payload.targeting.to_json()
    with experiment_change(experiment_id) as con:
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


# --- Assignment lookup -------------------------------------------------------
def _look_up(user_id: str, where: str, value: str) -> list[AssignmentLookup]:
    """The variant a user was given. Somebody who has none yet gets the variant the
    hash would pick now, if the targeting rules let them in. For an assigned user the
    hash proves nothing: it would say something else after the traffic split has
    changed."""
    with read_conn() as con:
        rows = con.execute(
            "select e.experiment_id, e.traffic_split, e.targeting, "
            "       arg_min(a.variant, a.assigned_at), min(a.assigned_at), "
            "       arg_min(a.eligibility, a.assigned_at) "
            "from raw.experiments e left join raw.assignments a "
            "  on a.experiment_id = e.experiment_id and a.user_id = ? "
            f"where {where} = ? group by all order by 1",
            [user_id, value],
        ).fetchall()
        known = con.execute(
            "select country, device_type, account_age_days from raw.user_covariates "
            "where user_id = ? limit 1", [user_id],
        ).fetchone()
    user = UserAttributes(**dict(zip(UserAttributes.model_fields, known or ())))

    def look_up(experiment_id, split, rules, variant, assigned_at, eligibility):
        if variant:
            check = Eligibility(True, json.loads(eligibility or "{}"))
        else:
            check = Targeting.from_json(rules).evaluate(user)
            if check.eligible is not False:
                variant = assign_variant(experiment_id, user_id, split)
        return AssignmentLookup(
            experiment_id=experiment_id, user_id=user_id, eligible=check.eligible,
            because=check.because, variant=variant, assigned_at=assigned_at,
            bucket=round(bucket(experiment_id, user_id), 6), traffic_split=split,
        )

    return [look_up(*row) for row in rows]


@router.get("/assign/{experiment_id}/{user_id}", response_model=AssignmentLookup)
def assign(experiment_id: str, user_id: str):
    """Which variant is this user in, or would they get? This only looks: the
    assignment service (``assignment_service/main.py``) is what assigns users."""
    found = _look_up(user_id, "e.experiment_id", experiment_id)
    if not found:
        raise HTTPException(status_code=404, detail="experiment not found")
    return found[0]


@router.get("/users/{user_id}/assignments", response_model=UserAssignments)
def user_assignments(user_id: str):
    """Every running experiment, with the variant this user has or would get."""
    return UserAssignments(user_id=user_id, assignments=_look_up(user_id, "e.status", "running"))
