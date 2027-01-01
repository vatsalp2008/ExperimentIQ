"""ExperimentIQ FastAPI application."""
from __future__ import annotations

import duckdb
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routers import analytics, experiments, health, registry, results
from api.ws import live_metrics
from db import WarehouseUnavailable

app = FastAPI(
    title="ExperimentIQ API",
    version="0.2.0",
    description="Experiment CRUD, statistical results, pipeline health, and a "
    "live-metrics WebSocket. Backed by the DuckDB warehouse.",
)

# The React dashboard (Phase 4) runs on a different origin in dev. Vite may pick
# any free port (5173, 5174, …), so allow any localhost origin in dev.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",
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


@app.exception_handler(WarehouseUnavailable)
def warehouse_unavailable(_: Request, error: WarehouseUnavailable) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(error)})


@app.exception_handler(duckdb.BinderException)
@app.exception_handler(duckdb.CatalogException)
def warehouse_outdated(_: Request, error: duckdb.Error) -> JSONResponse:
    """A table or column this code needs is missing: the code is newer than the
    warehouse, for example after a `git pull`."""
    return JSONResponse(status_code=503, content={"detail": (
        "The warehouse was built by an older version of this project. Update it with "
        "`make dbt-build`. If that is not enough, `make demo` creates a new one."
    )})


@app.get("/", tags=["root"])
def root():
    return {"service": "ExperimentIQ", "version": app.version, "docs": "/docs"}
