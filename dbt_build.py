"""Build the dbt models for a DuckDB warehouse, from Python.

dbt runs in a subprocess on purpose. Run in-process, dbt-duckdb holds on to its
read-write connection, and DuckDB then refuses every read-only connection to the
same file. A subprocess gives the file back as soon as it exits.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from config import DUCKDB_PATH, ROOT

DBT_DIR = ROOT / "warehouse" / "dbt_project"


class DbtBuildError(RuntimeError):
    """dbt finished with failing models or tests. The message is dbt's own output."""


def run_dbt_build(db_path: Path | str = DUCKDB_PATH, work_dir: Path | None = None) -> None:
    """Run every model and data test against ``db_path``.

    ``work_dir`` keeps dbt's target/ and logs/ out of the repo (used by tests).
    """
    cmd = [
        str(Path(sys.executable).with_name("dbt")), "build",
        "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR),
    ]
    if work_dir is not None:
        cmd += ["--target-path", str(work_dir / "target"), "--log-path", str(work_dir / "logs")]
    res = subprocess.run(
        cmd,
        cwd=DBT_DIR,
        env={**os.environ, "EXPERIMENTIQ_DUCKDB": str(Path(db_path).resolve())},
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise DbtBuildError((res.stdout + res.stderr)[-4000:])
