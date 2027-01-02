"""Event/record sinks.

The simulator writes through an :class:`EventSink` interface. The default
:class:`DuckDBSink` bulk-loads directly into the DuckDB raw layer (zero infra).
:class:`KafkaSink` streams the same events through Kafka without any change to the
simulator.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

import duckdb
import pandas as pd

from config import DUCKDB_PATH
from db import create_raw_tables


def insert(con: duckdb.DuckDBPyConnection, table: str, df: pd.DataFrame) -> int:
    """Append ``df`` to ``raw.<table>``. Returns the number of rows written.

    Columns go by their names. One that the table does not have is an error.
    """
    # DuckDB finds the DataFrame by its variable name. Registering it does the same, but
    # DuckDB 2 refuses that while an earlier result on the connection is partly read.
    con.execute(f"insert into raw.{table} by name select * from df")
    return len(df)


class EventSink(ABC):
    @abstractmethod
    def write(self, table: str, df: pd.DataFrame) -> int:
        """Persist ``df`` to ``table`` (unqualified name). Returns rows written."""

    def close(self) -> None:  # pragma: no cover - trivial
        pass


class DuckDBSink(EventSink):
    """Loads records straight into the DuckDB ``raw`` schema."""

    def __init__(self, db_path: Path | str = DUCKDB_PATH, reset: bool = True):
        self.db_path = Path(db_path)
        if reset and self.db_path.exists():
            self.db_path.unlink()
            wal = self.db_path.with_suffix(self.db_path.suffix + ".wal")
            if wal.exists():
                wal.unlink()
        self.con = duckdb.connect(str(self.db_path))
        create_raw_tables(self.con)

    def write(self, table: str, df: pd.DataFrame) -> int:
        return insert(self.con, table, df)

    def close(self) -> None:
        self.con.close()


class KafkaSink(EventSink):
    """Publishes the event stream to Kafka.

    Only the high-volume ``events`` table streams through Kafka; the dimension
    tables (experiments/assignments/user_covariates) are configuration data and
    are seeded straight into DuckDB (see ``cli.py kafka-seed``). A consumer drains
    the topic into ``raw.events``.
    """

    def __init__(self):
        from simulator import kafka_io

        self._kafka_io = kafka_io

    def write(self, table: str, df: pd.DataFrame) -> int:
        if table != "events":
            raise NotImplementedError(
                f"KafkaSink streams only 'events'; seed '{table}' via DuckDBSink"
            )
        return self._kafka_io.publish_events(df)
