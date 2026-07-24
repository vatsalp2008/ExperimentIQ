"""ExperimentIQ FastAPI backend (Phase 2).

Serves experiment CRUD, statistical results, pipeline health, and a live-metrics
WebSocket. Backed by the same DuckDB warehouse the simulator and dbt write to
(no new infrastructure -- Postgres/Redis are a later hardening step).
"""
