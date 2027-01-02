"""ExperimentIQ FastAPI application."""
from __future__ import annotations

import logging
import re

import duckdb
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocketException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.requests import HTTPConnection
from fastapi.responses import JSONResponse

from api.routers import analytics, experiments, health, registry, results
from api.ws import live_metrics, updates
from db import OUTDATED, WarehouseUnavailable

_log = logging.getLogger(__name__)

# The React dashboard (Phase 4) runs on a different origin in dev. Vite may pick
# any free port (5173, 5174, …), so allow any localhost origin in dev.
_DASHBOARD = r"http://(localhost|127\.0\.0\.1):\d+"


def _refuse_other_websites(connection: HTTPConnection) -> None:
    """Any website you visit can send requests to your computer. CORS only keeps it from
    reading the answers: a file upload or a WebSocket would still get through."""
    origin = connection.headers.get("origin")       # browsers always say where a page is from
    if origin is None or re.fullmatch(_DASHBOARD, origin):
        return
    if connection.scope["type"] == "websocket":
        raise WebSocketException(code=1008)
    raise HTTPException(status_code=403, detail=f"requests from {origin} are not allowed")


app = FastAPI(
    title="ExperimentIQ API",
    version="0.2.0",
    description="Experiment CRUD, statistical results, pipeline health, and "
    "WebSockets for new results. Backed by the DuckDB warehouse.",
    dependencies=[Depends(_refuse_other_websites)],
)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=_DASHBOARD,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(experiments.router)
app.include_router(results.router)
app.include_router(health.router)
app.include_router(analytics.router)
app.include_router(registry.router)
app.include_router(live_metrics.router)
app.include_router(updates.router)


@app.exception_handler(WarehouseUnavailable)
def warehouse_unavailable(_: Request, error: WarehouseUnavailable) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(error)})


@app.exception_handler(duckdb.BinderException)
@app.exception_handler(duckdb.CatalogException)
def warehouse_outdated(request: Request, error: duckdb.Error) -> JSONResponse:
    _log.warning("%s: %s", request.url.path, error)      # in case it has another reason
    return JSONResponse(status_code=503, content={"detail": OUTDATED})


@app.get("/", tags=["root"])
def root():
    return {"service": "ExperimentIQ", "version": app.version, "docs": "/docs"}
