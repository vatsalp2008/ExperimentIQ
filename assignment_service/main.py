"""The assignment service: which group of an experiment is this user in?

    make up             # Postgres and Redis
    make assignments    # http://localhost:8001/docs

Ask before showing the user anything. The first request decides, and every later one
gets the same answer. After any error, and for anybody who is not eligible, show the
control version: nothing was written down, so the user is not part of the experiment.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated

import duckdb
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StringConstraints

import kafka_io
from assignment_service import settings
from assignment_service.eligibility import UserAttributes
from assignment_service.log import AssignmentLog, LogUnavailable
from assignment_service.models import Variant
from assignment_service.publisher import Publisher
from db import OUTDATED, WarehouseUnavailable


@asynccontextmanager
async def _lifespan(app: FastAPI):
    with AssignmentLog() as app.state.log, Publisher(app.state.log):
        yield


app = FastAPI(
    title="ExperimentIQ assignment service",
    description="Decides once which group a user is in, and remembers it.",
    lifespan=_lifespan,
)


def _open_log(request: Request) -> AssignmentLog:
    return request.app.state.log


Log = Annotated[AssignmentLog, Depends(_open_log)]
Id = Annotated[str, StringConstraints(pattern=r"^[^\x00-\x1f]{1,128}$")]


class AssignmentRequest(UserAttributes):
    """The attributes are only needed if the experiment's targeting rules ask for them."""
    experiment_id: Id
    user_id: Id


class AssignmentOut(BaseModel):
    experiment_id: str
    user_id: str
    eligible: bool = True
    variant: Variant | None             # None: not eligible, so show the control version
    assigned_at: datetime | None
    eligibility: dict                   # the attributes that made the user eligible, or not


@app.post("/assignments", response_model=AssignmentOut, responses={201: {"model": AssignmentOut}})
def assign(req: AssignmentRequest, response: Response, log: Log):
    """The user's group in a running experiment. 201 if this request decided it."""
    found = settings.get(req.experiment_id)
    if found is None:
        raise HTTPException(status_code=404, detail="experiment not found")
    if found.status != "running":
        raise HTTPException(status_code=409, detail=f"the experiment is {found.status}, not running")
    # Whoever has a group keeps it, also when they or the rules have changed.
    if known := log.find(req.experiment_id, req.user_id):       # nearly always
        return known
    check = found.targeting.evaluate(req)
    if check.eligible is None:
        raise HTTPException(
            status_code=422,
            detail=f"this experiment's targeting rules also need: {', '.join(check.because)}",
        )
    if not check.eligible:
        return AssignmentOut(
            experiment_id=req.experiment_id, user_id=req.user_id, eligible=False,
            variant=None, assigned_at=None, eligibility=check.because,
        )
    assignment, is_new = log.assign(
        req.experiment_id, req.user_id, found.traffic_split, check.because
    )
    if is_new:
        response.status_code = 201
    return assignment


@app.get("/assignments/{experiment_id}/{user_id}", response_model=AssignmentOut)
def look_up(experiment_id: Id, user_id: Id, log: Log):
    """What was decided for this user, also after the experiment has ended."""
    assignment = log.find(experiment_id, user_id)
    if assignment is None:
        raise HTTPException(status_code=404, detail="this user was never assigned")
    return assignment


@app.get("/health")
def health(log: Log):
    """Assigning needs Postgres. Without Redis it is only slower. Without Kafka, the
    assignments wait until it is there (``unpublished``)."""
    postgres = log.is_up()
    return {
        "status": "ok", "postgres": postgres, "redis": settings.cache_is_up(),
        "kafka": kafka_io.is_up(), "unpublished": log.count_unpublished() if postgres else None,
    }


@app.exception_handler(LogUnavailable)
@app.exception_handler(WarehouseUnavailable)
def unavailable(_: Request, error: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(error)})


@app.exception_handler(duckdb.BinderException)
def warehouse_outdated(_: Request, error: duckdb.Error) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": OUTDATED})
