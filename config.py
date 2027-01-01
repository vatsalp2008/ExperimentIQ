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

# Smallest relative change an experiment should be able to detect, unless it sets
# its own (0.10 = a 10% lift). "Enough users" in the ship decision means this.
DEFAULT_MIN_EFFECT = 0.10

# Demo experiment used by the CLI end-to-end flow.
DEMO_EXPERIMENT_ID = "exp_001"
