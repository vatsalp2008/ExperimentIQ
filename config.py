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

# Optional services, at the addresses `make up` gives them. The password protects
# nothing: the database only listens on this computer.
POSTGRES_URL = os.environ.get(
    "EXPERIMENTIQ_POSTGRES_URL",
    "postgresql://experimentiq:experimentiq@127.0.0.1:5433/experimentiq",
)
REDIS_URL = os.environ.get("EXPERIMENTIQ_REDIS_URL", "redis://127.0.0.1:6380/0")
MLFLOW_URL = os.environ.get("EXPERIMENTIQ_MLFLOW_URL", "http://127.0.0.1:5001")
KAFKA_BOOTSTRAP = os.environ.get("EXPERIMENTIQ_KAFKA_BOOTSTRAP", "127.0.0.1:9092")

# Schemas
RAW_SCHEMA = "raw"

# Smallest relative change an experiment should be able to detect, unless it sets
# its own (0.10 = a 10% lift). "Enough users" in the ship decision means this.
DEFAULT_MIN_EFFECT = 0.10

# Demo experiment used by the CLI end-to-end flow.
DEMO_EXPERIMENT_ID = "exp_001"
