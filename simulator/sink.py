"""Rows from a DataFrame into the raw layer of the warehouse."""
from __future__ import annotations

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


class DuckDBSink:
    """Loads records into a warehouse of its own. ``reset``: a new one, in place of the old."""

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
