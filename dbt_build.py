"""Build the dbt models for a DuckDB warehouse. `make dbt-build` ends up here too.

dbt runs in a subprocess on purpose. Run in-process, dbt-duckdb holds on to its
read-write connection, and DuckDB then refuses every read-only connection to the
same file. A subprocess gives the file back as soon as it exits. Requests to the
API wait until then (see db.py).

The large models are incremental: a build adds what was stored since the last one. That
is only right while everything from before is still the same. So each build writes down
what it was made from (``raw.last_build``), and the next one compares. If anything has
changed besides new rows, dbt starts over. That takes longer and gives the same models.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import duckdb

from config import DUCKDB_PATH, ROOT
from db import WarehouseUnavailable, exclusive

DBT_DIR = ROOT / "warehouse" / "dbt_project"

# What the raw layer holds: the newest load, how many rows, and when experiments end.
_RAW_STATE = """
select
    (select coalesce(max(loaded_at), '-infinity') from (
        select loaded_at from raw.events union all select loaded_at from raw.assignments)) as until,
    (select count(*) from raw.events)      as n_events,
    (select count(*) from raw.assignments) as n_assignments,
    (select list({'experiment_id': experiment_id, 'end_date': end_date} order by experiment_id)
     from raw.experiments)                 as ends
"""

# Rows that are not newer than the last build. There have to be as many as there were then.
_STILL_THERE = """
select (select count(*) from raw.events where loaded_at > until is not true) = n_events
   and (select count(*) from raw.assignments where loaded_at > until is not true) = n_assignments
from raw.last_build
"""

# Events from before the last build that count now and didn't then, or the other way round,
# because their experiment ends at another time, is gone, or didn't exist yet.
_COUNTED_DIFFERENTLY = """
with built as (
    select unnest(ends, recursive := true) from raw.last_build
),
ends as (
    select
        experiment_id,
        if(b.experiment_id is null, '-infinity', coalesce(b.end_date, 'infinity')) as before,
        if(x.experiment_id is null, '-infinity', coalesce(x.end_date, 'infinity')) as now
    from built b full join raw.experiments x using (experiment_id)
)
select count(*) > 0
from ends
join raw.assignments a using (experiment_id)
join raw.events e using (user_id)
join raw.last_build l on e.loaded_at <= l.until and a.loaded_at <= l.until
where before <> now and e.ts > least(before, now) and e.ts <= greatest(before, now)
"""


class DbtBuildError(RuntimeError):
    """dbt finished with failing models or tests. The message is dbt's own summary."""


def run_dbt(
    command: str,
    db_path: Path | str = DUCKDB_PATH,
    work_dir: Path | None = None,
    quiet: bool = False,
    start_over: bool = False,
) -> subprocess.CompletedProcess:
    """``run`` the models, ``test`` the data, or ``build``: both, in the right order.

    ``quiet`` keeps the output for the caller instead of printing it. ``work_dir``
    keeps dbt's target/ and logs/ out of the repo (used by tests). ``start_over`` is for
    what nobody can notice, such as a raw event that was edited by hand.
    """
    cmd = [str(Path(sys.executable).with_name("dbt")), command,
           "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)]
    if quiet:
        cmd.append("--no-use-colors")
    if work_dir is not None:
        cmd += ["--target-path", str(work_dir / "target"), "--log-path", str(work_dir / "logs")]
    with exclusive(Path(db_path)) as connect:
        if command != "test":
            code = _hash_of_the_models()
            with connect() as con:
                reason = "as you asked" if start_over else why_start_over(con, code)
                before = con.execute(_RAW_STATE).fetchall()
                con.execute("delete from raw.last_build")       # if this build fails, there is none
            if reason:
                cmd.append("--full-refresh")
            if not quiet:
                print(f"Building all models from scratch: {reason}." if reason else
                      "Adding what is new since the last build.", flush=True)
        result = subprocess.run(
            cmd,
            cwd=DBT_DIR,
            env={**os.environ, "EXPERIMENTIQ_DUCKDB": str(Path(db_path).resolve())},
            capture_output=quiet,
            text=True,
        )
        if command != "test" and result.returncode == 0:
            _write_down(connect, code, before)
    return result


def run_dbt_build(db_path: Path | str = DUCKDB_PATH, work_dir: Path | None = None) -> None:
    """Run every model and data test against ``db_path``, or raise :class:`DbtBuildError`."""
    res = run_dbt("build", db_path, work_dir, quiet=True)
    if res.returncode != 0:
        output = res.stdout + res.stderr
        # The failures are listed at the end, each with its message first and then
        # possibly a very long stack trace. So keep the start of that list.
        summary = output.rfind("Completed with")
        raise DbtBuildError(output[summary:summary + 2000] if summary >= 0 else output[-2000:])


def why_start_over(con: duckdb.DuckDBPyConnection, code: str) -> str | None:
    """Why adding new rows to the models would not be enough. None: it is enough."""
    last = con.execute("select code from raw.last_build").fetchall()
    if not last or last[0][0] is None:
        return "there is no complete build to add to"
    if last[0][0] != code:
        return "the models have changed"
    if not con.execute(_STILL_THERE).fetchall()[0][0]:
        return "events or assignments were deleted or replaced"
    if con.execute(_COUNTED_DIFFERENTLY).fetchall()[0][0]:
        return "an experiment was deleted or ends at another time"
    return None


def _write_down(connect, code: str, before: list[tuple]) -> None:
    """Leave the next build a note of what this one was made from."""
    try:
        with connect() as con:
            after = con.execute(_RAW_STATE).fetchall()
            # dbt takes a few seconds, and until it has opened the file, another program
            # can still write to it. Then nobody knows what the models were made from.
            con.execute(
                "insert into raw.last_build by name select *, ? as code, "
                f"make_timestamp(epoch_us(now())) as built_at from ({_RAW_STATE})",
                [code if after == before else None])
    except WarehouseUnavailable:
        pass            # somebody else has opened the file. The next build starts over.


def _hash_of_the_models() -> str:
    """Changes with the SQL of any model."""
    digest = hashlib.sha256()
    for file in [DBT_DIR / "dbt_project.yml", *sorted(DBT_DIR.glob("macros/**/*.sql")),
                 *sorted(DBT_DIR.glob("models/**/*.sql"))]:
        digest.update(f"{file.relative_to(DBT_DIR)}\0".encode() + file.read_bytes() + b"\0")
    return digest.hexdigest()
