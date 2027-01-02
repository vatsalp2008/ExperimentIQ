"""Copies the assignment log from Postgres into the warehouse, for the analysis.

They also get there through Kafka, see kafka_load.py. This way needs no Kafka.
"""
from __future__ import annotations

import json

import duckdb
import pandas as pd

import db
from assignment_service.log import AssignmentLog
from assignment_service.models import Assignment
from simulator.sink import insert


def copy_to_warehouse() -> int:
    """Add the assignments that ``raw.assignments`` does not have yet; how many?

    It compares both sides instead of remembering where the last copy ended, so a row
    cannot be missed or copied twice.
    """
    with AssignmentLog() as log:
        logged = pd.DataFrame(
            [a.model_dump() for a in log.all()], columns=list(Assignment.model_fields)
        )
    # The warehouse keeps times in UTC without a zone, like the simulator.
    logged["assigned_at"] = pd.to_datetime(logged["assigned_at"], utc=True).dt.tz_localize(None)
    logged["eligibility"] = logged["eligibility"].map(json.dumps)
    with db.write_conn() as con:
        return add_missing(con, logged)


def add_missing(con: duckdb.DuckDBPyConnection, logged: pd.DataFrame) -> int:
    """Experiments that are no longer in the warehouse are left out."""
    missing = con.execute(
        "select distinct on (experiment_id, user_id) * from logged "
        "semi join raw.experiments using (experiment_id) "
        "anti join raw.assignments using (experiment_id, user_id) order by assigned_at"
    ).df()
    return insert(con, "assignments", missing)
