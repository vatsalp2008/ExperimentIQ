"""Build the dbt models for a DuckDB warehouse. `make dbt-build` ends up here too.

dbt runs in a subprocess on purpose. Run in-process, dbt-duckdb holds on to its
read-write connection, and DuckDB then refuses every read-only connection to the
same file. A subprocess gives the file back as soon as it exits. Requests to the
API wait until then (see db.py).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from config import DUCKDB_PATH, ROOT
from db import exclusive

DBT_DIR = ROOT / "warehouse" / "dbt_project"


class DbtBuildError(RuntimeError):
    """dbt finished with failing models or tests. The message is dbt's own summary."""


def run_dbt(
    command: str,
    db_path: Path | str = DUCKDB_PATH,
    work_dir: Path | None = None,
    quiet: bool = False,
) -> subprocess.CompletedProcess:
    """``run`` the models, ``test`` the data, or ``build``: both, in the right order.

    ``quiet`` keeps the output for the caller instead of printing it. ``work_dir``
    keeps dbt's target/ and logs/ out of the repo (used by tests).
    """
    cmd = [str(Path(sys.executable).with_name("dbt")), command,
           "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)]
    if quiet:
        cmd.append("--no-use-colors")
    if work_dir is not None:
        cmd += ["--target-path", str(work_dir / "target"), "--log-path", str(work_dir / "logs")]
    with exclusive(Path(db_path)):
        return subprocess.run(
            cmd,
            cwd=DBT_DIR,
            env={**os.environ, "EXPERIMENTIQ_DUCKDB": str(Path(db_path).resolve())},
            capture_output=quiet,
            text=True,
        )


def run_dbt_build(db_path: Path | str = DUCKDB_PATH, work_dir: Path | None = None) -> None:
    """Run every model and data test against ``db_path``, or raise :class:`DbtBuildError`."""
    res = run_dbt("build", db_path, work_dir, quiet=True)
    if res.returncode != 0:
        output = res.stdout + res.stderr
        # The failures are listed at the end, each with its message first and then
        # possibly a very long stack trace. So keep the start of that list.
        summary = output.rfind("Completed with")
        raise DbtBuildError(output[summary:summary + 2000] if summary >= 0 else output[-2000:])
