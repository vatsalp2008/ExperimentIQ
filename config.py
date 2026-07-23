"""Shared configuration and paths for ExperimentIQ.

Single source of truth for the DuckDB warehouse location so the simulator,
dbt, and the CLI all point at the same file.
"""
from __future__ import annotations

import os
from pathlib import Path

# Repo root (this file lives at the root).
ROOT = Path(__file__).resolve().parent

# Local DuckDB warehouse. Overridable via env for dbt/CI.
DUCKDB_PATH = Path(os.environ.get("EXPERIMENTIQ_DUCKDB", ROOT / "experimentiq.duckdb"))

# Schemas
RAW_SCHEMA = "raw"

# Demo experiment used by the CLI end-to-end flow.
DEMO_EXPERIMENT_ID = "exp_001"
