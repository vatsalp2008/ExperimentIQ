"""Copies the assignment log from Postgres into the warehouse, for the analysis."""
from __future__ import annotations

import json

import pandas as pd

import db
from assignment_service.log import AssignmentLog
from assignment_service.models import Assignment
from simulator.sink import insert


def copy_to_warehouse() -> int:
    """Add the assignments that ``raw.assignments`` does not have yet; how many?

    It compares both sides instead of remembering where the last copy ended, so a row
    cannot be missed or copied twice. Experiments that are no longer in the warehouse
    are left out.
    """
    with AssignmentLog() as log:
        logged = pd.DataFrame(
            [a.model_dump() for a in log.all()], columns=list(Assignment.model_fields)
        )
    # The warehouse keeps times in UTC without a zone, like the simulator.
    logged["assigned_at"] = pd.to_datetime(logged["assigned_at"], utc=True).dt.tz_localize(None)
    logged["eligibility"] = logged["eligibility"].map(json.dumps)
    with db.write_conn() as con:
        missing = con.execute(
            "select * from logged semi join raw.experiments using (experiment_id) "
            "anti join raw.assignments using (experiment_id, user_id)"
        ).df()
        return insert(con, "assignments", missing)
