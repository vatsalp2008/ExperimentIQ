"""Every connection to the DuckDB warehouse goes through here.

DuckDB allows either many readers or one writer. That holds between processes (the
second one gets an error) and inside one process, where a read-only and a
read-write connection to the same file refuse to coexist. So this module hands out
connections under a lock: any number of readers together, or one writer alone.
A request that arrives while data is being loaded waits for it instead of failing.

Connections are short-lived, one per request. Never open one inside another: the
inner one would wait for the outer one forever.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

import duckdb

from config import DUCKDB_PATH

# How long to wait for another PROCESS (`make dbt-build`, a DuckDB shell) to let go
# of the file. Inside this process the lock below does the waiting, without a limit.
OTHER_PROCESS_TIMEOUT_S = 15.0

# "Read-only" in DuckDB protects the database and nothing else: SQL could still read any
# file on this computer, or write one with COPY. This closes that, and SQL cannot undo it.
# It has to be passed when connecting. All connections of a process share the setting,
# and DuckDB crashes when several threads change it with SET at the same moment.
_READ_ONLY_CONFIG = {"enable_external_access": "false"}


class WarehouseUnavailable(RuntimeError):
    """The warehouse does not exist yet, or another program is holding on to it."""


class _ReadWriteLock:
    """Many readers or one writer. A waiting writer goes before new readers, so a
    busy dashboard cannot hold up a write forever."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._readers = 0
        self._writing = False
        self._writers_waiting = 0

    @contextmanager
    def shared(self):
        with self._changed:
            self._changed.wait_for(lambda: not self._writing and not self._writers_waiting)
            self._readers += 1
        try:
            yield
        finally:
            with self._changed:
                self._readers -= 1
                self._changed.notify_all()

    @contextmanager
    def exclusive(self):
        with self._changed:
            self._writers_waiting += 1
            try:
                self._changed.wait_for(lambda: not self._writing and not self._readers)
                self._writing = True
            finally:
                self._writers_waiting -= 1
                self._changed.notify_all()
        try:
            yield
        finally:
            with self._changed:
                self._writing = False
                self._changed.notify_all()


_lock = _ReadWriteLock()


def _connect(read_only: bool) -> duckdb.DuckDBPyConnection:
    if not DUCKDB_PATH.exists():       # connecting to write would create an empty one
        raise WarehouseUnavailable("There is no warehouse yet. Create one with `make demo`.")
    deadline = time.monotonic() + OTHER_PROCESS_TIMEOUT_S
    while True:
        try:
            return duckdb.connect(
                str(DUCKDB_PATH), read_only=read_only,
                config=_READ_ONLY_CONFIG if read_only else {},
            )
        except duckdb.IOException as e:
            if "lock" not in str(e).lower():
                raise
            if time.monotonic() >= deadline:
                raise WarehouseUnavailable(
                    "Another program is using the warehouse. Try again when it is done."
                ) from e
            time.sleep(0.1)


@contextmanager
def read_conn():
    """Reads the warehouse, and nothing else on this computer."""
    with _lock.shared():
        con = _connect(read_only=True)
        try:
            yield con
        finally:
            con.close()


@contextmanager
def write_conn():
    """One transaction: committed on success, rolled back if anything raises."""
    with _lock.exclusive():
        con = _connect(read_only=False)
        try:
            con.begin()
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()


def exclusive():
    """Keep this process away from the file while another program works on it (dbt)."""
    return _lock.exclusive()


def marts_exist() -> bool:
    """True if the dbt marts have been built (warehouse is queryable)."""
    if not DUCKDB_PATH.exists():
        return False
    with read_conn() as con:
        return bool(con.execute(
            "select 1 from information_schema.tables "
            "where table_schema = 'main' and table_name = 'experiment_metrics'"
        ).fetchone())
