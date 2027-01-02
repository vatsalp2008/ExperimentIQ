"""Experiment registry: the version history of every experiment definition.

``raw.experiments`` holds the current definition. ``raw.experiment_versions`` is
append-only and keeps every definition an experiment has ever had. Anything that
changes an experiment does so inside :func:`experiment_change` and calls
:func:`record_version` there, so the history cannot miss a change and the assignment
service cannot keep using the old settings.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime, timezone

import duckdb

import db
from assignment_service import settings

# The fields that make up a definition.
CONFIG_FIELDS = (
    "name", "hypothesis", "primary_metric", "guardrail_metrics",
    "traffic_split", "min_effect", "status", "targeting",
)


def config_hash(
    name: str | None,
    hypothesis: str | None,
    primary_metric: str | None,
    guardrail_metrics: list[str] | None,
    traffic_split: float,
    min_effect: float,
    status: str,
    targeting: str | None = None,
) -> str:
    """Stable md5 of the config fields. Identical config → identical hash, so a
    "publish" that changes nothing does not create a spurious new version."""
    config = {
        "name": name or "",
        "hypothesis": hypothesis or "",
        "primary_metric": primary_metric or "",
        "guardrail_metrics": sorted(guardrail_metrics or []),
        "traffic_split": round(float(traffic_split), 6),
        "min_effect": round(float(min_effect), 6),
        "status": status,
    }
    if targeting:       # without rules, the hash stays what it was before there were any
        config["targeting"] = targeting
    return hashlib.md5(json.dumps(config, sort_keys=True).encode("utf-8")).hexdigest()


@contextmanager
def experiment_change(experiment_id: str):
    """One transaction (see ``db.write_conn``) that changes an experiment."""
    with db.write_conn() as con:
        yield con
    settings.forget(experiment_id)          # not before the change is visible


def record_version(con: duckdb.DuckDBPyConnection, experiment_id: str) -> int | None:
    """Append the experiment's current definition to its history.

    Returns the new version number, or None if the definition is the same as the
    latest recorded version.
    """
    fields = ", ".join(CONFIG_FIELDS)
    current = con.execute(
        f"select {fields} from raw.experiments where experiment_id = ?", [experiment_id]
    ).fetchone()
    if current is None:
        raise ValueError(f"unknown experiment '{experiment_id}'")
    new_hash = config_hash(*current)
    latest_version, latest_hash = con.execute(
        "select version, config_hash from raw.experiment_versions "
        "where experiment_id = ? order by version desc limit 1",
        [experiment_id],
    ).fetchone() or (0, None)
    if new_hash == latest_hash:
        return None
    version = latest_version + 1
    row = [experiment_id, version, *current, new_hash,
           datetime.now(timezone.utc).replace(tzinfo=None)]
    con.execute(
        f"insert into raw.experiment_versions (experiment_id, version, {fields}, "
        f"config_hash, created_at) values ({', '.join('?' * len(row))})",
        row,
    )
    return version
