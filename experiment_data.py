"""Simulated data for any experiment that has been defined.

Creating an experiment only stores its definition. Until users are assigned and
their events arrive there is nothing to analyse. This module stands in for that
traffic: it simulates users with the experiment's own split and metrics, loads them
into the raw layer, and rebuilds the dbt models.

Every experiment gets users of its own, so loading one never changes the numbers of
another. Shared by the CLI and the API.
"""
from __future__ import annotations

import hashlib
import struct
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

import duckdb
import pandas as pd

import db
from assignment_service.eligibility import Targeting
from dbt_build import run_dbt_build
from registry import experiment_change, record_version
from simulator import scenarios
from simulator.ecommerce_simulator import SimConfig, build_assignments, generate_events
from simulator.sink import insert
from simulator.user_profiles import generate_covariates, generate_users

# Enough to detect a 10% change in any metric when the traffic is split 50/50.
# Revenue per user varies the most and needs 30,000 to 40,000 active users.
DEFAULT_USERS = 50_000
DEFAULT_DAYS = 21


class DataExistsError(Exception):
    """The experiment already has data, and the caller did not ask to replace it."""


@dataclass(frozen=True)
class LoadedData:
    experiment_id: str
    scenario: scenarios.Scenario
    n_users: int
    n_events: int
    start_date: datetime
    end_date: datetime


def generate(experiment_id: str, scenario: str = "winner", **options) -> LoadedData:
    """:func:`load`, then rebuild the dbt models so the results can be read."""
    loaded = load(experiment_id, scenario, **options)
    run_dbt_build(db.DUCKDB_PATH)       # the one that load() wrote to
    return loaded


def load(
    experiment_id: str,
    scenario: str = "winner",
    *,
    n_users: int = DEFAULT_USERS,
    n_days: int = DEFAULT_DAYS,
    replace: bool = False,
    send: Callable[[pd.DataFrame, pd.DataFrame], None] | None = None,
) -> LoadedData:
    """Simulate users and events for an experiment and write them to the raw layer.

    The experiment runs for ``n_days`` from its start date. Without a start date it
    gets the most recent period that is complete. A draft becomes ``running``.

    ``send`` gets the assignments and the events instead, if they take another way into the
    warehouse, such as Kafka. What is known about the users from before is stored here.
    """
    with db.read_conn() as con:
        row = con.execute(
            "select primary_metric, guardrail_metrics, traffic_split, start_date, targeting "
            "from raw.experiments where experiment_id = ?",
            [experiment_id],
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown experiment '{experiment_id}'")
        if not replace:
            _refuse_if_loaded(con, experiment_id)
    primary, guardrails, split, start, rules = row
    targeting = Targeting.from_json(rules)

    start = datetime.combine(start, time.min) if start else _latest_full_period(n_days)
    users_seed, covariates_seed, events_seed = _seeds(experiment_id)
    cfg = SimConfig(
        experiment_id=experiment_id, n_users=n_users, n_days=n_days, traffic_split=split,
        start_date=start, seed=events_seed, targeting=targeting,
        effect=scenarios.effect_for(scenario, primary, list(guardrails or [])),
    )
    users = generate_users(
        n_users, seed=users_seed, prefix=f"{experiment_id}_user", targeting=targeting
    )
    covariates = generate_covariates(users, seed=covariates_seed)
    if targeting.max_account_age_days == 0:     # nobody has a history from before they joined
        covariates[["pre_exp_revenue", "pre_exp_sessions", "pre_exp_purchases"]] = 0
    assignments = build_assignments(users, cfg)
    events = generate_events(users, assignments, cfg)

    end = start + timedelta(days=n_days)
    with experiment_change(experiment_id) as con:
        if replace:
            delete(con, experiment_id)
        else:
            _refuse_if_loaded(con, experiment_id)   # again: simulating took a while
        insert(con, "user_covariates", covariates)
        if send is None:
            insert(con, "assignments", assignments)
            insert(con, "events", events)
        con.execute(
            "update raw.experiments set start_date = ?, end_date = ?, "
            "status = case status when 'draft' then 'running' else status end "
            "where experiment_id = ?",
            [start, end, experiment_id],
        )
        record_version(con, experiment_id)
    if send is not None:
        send(assignments, events)
    return LoadedData(
        experiment_id=experiment_id, scenario=scenarios.get(scenario),
        n_users=n_users, n_events=len(events), start_date=start, end_date=end,
    )


def _seeds(experiment_id: str) -> tuple[int, int, int]:
    """Seeds for users, covariates and events. They follow from the experiment id, so
    generating the same data twice gives the same data. They differ from each other:
    one shared seed would tie a user's country to the days that user is active."""
    return struct.unpack(">3I", hashlib.md5(experiment_id.encode()).digest()[:12])


def _latest_full_period(n_days: int) -> datetime:
    """Start of the last ``n_days`` days whose events have all arrived by now. Late
    ones take up to three days."""
    today = datetime.combine(datetime.now(timezone.utc), time.min)
    return today - timedelta(days=n_days + 3)


def _refuse_if_loaded(con: duckdb.DuckDBPyConnection, experiment_id: str) -> None:
    n = con.execute(
        "select count(*) from raw.assignments where experiment_id = ?", [experiment_id]
    ).fetchone()[0]
    if n:
        raise DataExistsError(f"'{experiment_id}' already has data from {n:,} users")


def delete(
    con: duckdb.DuckDBPyConnection, experiment_id: str, keep_assignments: bool = False
) -> None:
    """Remove an experiment's assignments, and everything about the users who are in
    no other experiment."""
    con.execute(
        "create temp table only_here as "
        "select user_id from raw.assignments where experiment_id = ? "
        "except select user_id from raw.assignments where experiment_id <> ?",
        [experiment_id, experiment_id],
    )
    for table in ("events", "user_covariates"):
        con.execute(f"delete from raw.{table} where user_id in (from only_here)")
    if not keep_assignments:
        con.execute("delete from raw.assignments where experiment_id = ?", [experiment_id])
    con.execute("drop table only_here")
