"""DuckDB connection helpers for the API.

DuckDB allows one read-write process at a time but many concurrent readers when
opened read-only. The API opens short-lived connections per request: read-only
for queries, read-write only for the few CRUD mutations. This keeps things simple
and avoids holding a global lock.
"""
from __future__ import annotations

from contextlib import contextmanager

import duckdb

from config import DUCKDB_PATH


@contextmanager
def read_conn():
    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)
    try:
        yield con
    finally:
        con.close()


@contextmanager
def write_conn():
    """One transaction: committed on success, rolled back if anything raises."""
    con = duckdb.connect(str(DUCKDB_PATH), read_only=False)
    try:
        con.begin()
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def marts_exist() -> bool:
    """True if the dbt marts have been built (warehouse is queryable)."""
    if not DUCKDB_PATH.exists():
        return False
    try:
        with read_conn() as con:
            tables = {
                r[0]
                for r in con.execute(
                    "select table_name from information_schema.tables"
                ).fetchall()
            }
        return "experiment_metrics" in tables
    except duckdb.Error:
        return False
