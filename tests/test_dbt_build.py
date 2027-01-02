"""Incremental builds. Adding what is new must give the same models as starting over, and
dbt has to start over whenever adding would not be enough."""
import shutil
from types import SimpleNamespace

import duckdb
import pytest

import db
import dbt_build
from db import WarehouseUnavailable, create_raw_tables


def add(path, *events, assigned=(), sql=()):
    """One load: events as (id, user, time, more columns), and users as (experiment, user,
    group, time). All of it in June 2026."""
    with duckdb.connect(str(path)) as con:
        con.begin()
        create_raw_tables(con)
        for statement in sql:
            con.execute(statement)
        for experiment, user, variant, at in assigned:
            con.execute(
                "insert into raw.assignments by name select ? as experiment_id, ? as user_id, "
                "? as variant, ?::timestamp as assigned_at", [experiment, user, variant, f"2026-06-{at}"])
        for event_id, user, at, *more in events:
            row = {"event_id": event_id, "user_id": user, "session_id": f"{user}-{at[:2]}", "event_type": "pageview",
                   "ts": f"2026-06-{at}", "received_at": f"2026-06-{at}", "is_bot": False, **dict(*more)}
            con.execute(f"insert into raw.events ({', '.join(row)}) values ({', '.join('?' * len(row))})",
                        list(row.values()))
        con.commit()


def experiment(name, end):
    return ("insert into raw.experiments by name select "
            f"'{name}' as experiment_id, 'ctr' as primary_metric, ['error_rate'] as guardrail_metrics, 0.5 as "
            f"traffic_split, timestamp '2026-06-01' as start_date, {end} as end_date")


def models(path):
    """Everything dbt has built."""
    with duckdb.connect(str(path), read_only=True) as con:
        names = con.execute("select table_name from information_schema.tables where table_schema = 'main'").fetchall()
        return {name: sorted(
            (tuple(sorted(v) if isinstance(v, list) else v for v in row) for row in con.execute(f"from {name}").fetchall()),
            key=repr) for (name,) in names}


def test_adding_gives_the_same_models_as_starting_over(tmp_path):
    path = tmp_path / "models.duckdb"

    def build(path, **options):
        with duckdb.connect(str(path)) as con:
            reason = dbt_build.why_start_over(con, dbt_build._hash_of_the_models())
        result = dbt_build.run_dbt("build", path, path.parent, quiet=True, **options)
        assert result.returncode == 0, result.stdout[-2000:]
        return reason

    add(path, sql=[experiment("one", "timestamp '2026-06-08'")])
    assert build(path) is not None                  # the first build, and there are no events yet
    add(
        path,
        ("a1", "ann", "01 10:00", {"load_time_ms": 900.0, "is_error": False}),
        ("a2", "ann", "01 10:05", {"event_type": "purchase", "revenue": 20.0}),
        ("b1", "bob", "01 23:50", {"load_time_ms": 500.0, "is_error": False}),
        ("b2", "bob", "02 12:00"),
        ("b5", "bob", "06 12:00"),                      # nothing else happens on this day
        ("c1", "cat", "02 09:00", {"is_error": True}),
        ("c2", "cat", "04 09:00", {"event_type": "click"}),
        ("d1", "dan", "02 08:00", {"event_type": "purchase", "revenue": 8.0}),      # not assigned yet
        ("f1", "fay", "01 12:00"),                      # nothing else happens in this experiment
        ("x1", "bob", "03 08:00", {"is_bot": True}),
        assigned=[("one", "ann", "treatment", "01"), ("one", "bob", "control", "01"), ("one", "cat", "control", "02"),
                  ("three", "fay", "control", "01")],
        sql=[experiment("three", "null")],
    )
    assert build(path) is None
    assert len(models(path)["int_user_daily"]) == 7
    add(
        path,
        ("a3", "ann", "03 10:00", {"load_time_ms": 700.0, "is_error": False}),      # a new day
        ("b3", "bob", "01 23:40", {"load_time_ms": 300.0, "received_at": "2026-06-03"}),    # a late event
        ("a2", "ann", "01 10:05", {"event_type": "purchase", "revenue": 99.0, "received_at": "2026-05-01"}),   # again
        ("a1", "ann", "05 10:00", {"received_at": "2026-05-01"}),                   # again, on another day
        ("x1", "bob", "04 08:00"),                                                  # this time it isn't a bot
        ("b4", "bob", "08 12:00", {"event_type": "click"}),                         # after the old end
        ("e1", "eve", "02 12:00"),
        ("e1", "eve", "02 12:00"),
        assigned=[("one", "dan", "control", "01"), ("one", "eve", "treatment", "01"),
                  ("one", "cat", "treatment", "01"),                                # really in the other group
                  ("one", "bob", "treatment", "01"), ("one", "ann", "control", "02"),       # a mistake: the first counts
                  ("two", "ann", "control", "01"), ("two", "cat", "control", "03")],
        sql=[experiment("two", "null"), "update raw.experiments set end_date = '2026-06-10' where experiment_id = 'one'"],
    )
    assert build(path) is None
    added = models(path)
    assert sorted(row[:4][0::2] + (str(row[3]),) for row in added["int_user_daily"] if row[0] == "one") == [
        ("one", "ann", "2026-06-01"), ("one", "ann", "2026-06-03"),
        ("one", "bob", "2026-06-01"), ("one", "bob", "2026-06-02"), ("one", "bob", "2026-06-04"),
        ("one", "bob", "2026-06-06"), ("one", "bob", "2026-06-08"),
        ("one", "cat", "2026-06-02"), ("one", "cat", "2026-06-04"),
        ("one", "dan", "2026-06-02"), ("one", "eve", "2026-06-02"),
    ]

    fresh = tmp_path / "fresh" / path.name          # dbt's views only work under this name
    fresh.parent.mkdir()
    shutil.copy(path, fresh)
    build(fresh, start_over=True)
    afresh = models(fresh)
    assert afresh.keys() == added.keys()
    for name in afresh:
        assert added[name] == afresh[name], name


@pytest.fixture
def dbt(monkeypatch):
    """Stands in for dbt: notes whether it was told to start over, and succeeds."""
    fake = SimpleNamespace(started_over=[], result=0, meanwhile=lambda: None)

    def run(command, **_):
        fake.started_over.append("--full-refresh" in command)
        fake.meanwhile()
        return SimpleNamespace(returncode=fake.result, stdout="", stderr="")

    monkeypatch.setattr(dbt_build.subprocess, "run", run)
    return fake


@pytest.fixture
def built(tmp_path, dbt):
    """A warehouse that has just been built."""
    path = tmp_path / "small.duckdb"
    add(
        path, ("a1", "ann", "02 10:00"), ("a2", "ann", "05 10:00"), ("b1", "bob", "02 11:00"), ("b2", "bob", "20 11:00"),
        assigned=[("ends", "ann", "control", "01"), ("ends", "bob", "treatment", "01"), ("goes_on", "bob", "control", "01"),
                  ("unknown", "ann", "control", "01")],
        sql=[experiment("ends", "timestamp '2026-06-08'"), experiment("goes_on", "null"), experiment("empty", "null")],
    )
    dbt_build.run_dbt("build", path)
    dbt_build.run_dbt("build", path)
    assert dbt.started_over == [True, False]
    dbt.started_over.clear()
    return path


NEW = "insert into raw.events by name select 'n1' as event_id, 'ann' as user_id, timestamp '2026-06-03' as ts"
ENDS = "update raw.experiments set end_date = {} where experiment_id = '{}'".format


@pytest.mark.parametrize("change, reason", [
    ("select 1", None),
    (NEW, None),
    ("insert into raw.events by name select * exclude (loaded_at) from raw.events", None),      # all of them again
    ("insert into raw.assignments by name select 'ends' as experiment_id, 'cat' as user_id", None),
    (experiment("three", "timestamp '2026-06-03'"), None),
    ("update raw.experiments set status = 'stopped', name = 'New', start_date = '2026-06-02'", None),
    (experiment("three", "null") + "; insert into raw.assignments by name select 'three' as experiment_id, 'ann' as "
     "user_id", None),                                          # with a user who has been here before
    (ENDS("'2026-06-07'", "ends"), None),                       # there is no event in between
    (ENDS("'2026-06-05 10:00'", "ends"), None),                 # the last event happens just in time
    (f"{ENDS("'2026-06-15'", "ends")}; {NEW.replace("-03'", "-10'")}", None),      # and there is a new one
    (ENDS("'2026-06-21'", "goes_on"), None),
    (ENDS("null", "empty"), None),
    ("delete from raw.experiments where experiment_id = 'empty'", None),
    (ENDS("'2026-06-04'", "ends"), "ends at another time"),     # one event less
    (ENDS("'2026-06-20 11:00'", "ends"), "ends at another time"),       # one more
    (ENDS("null", "ends"), "ends at another time"),
    (ENDS("'2026-06-20 10:59'", "goes_on"), "ends at another time"),
    ("delete from raw.experiments where experiment_id = 'ends'", "an experiment was deleted"),
    ("delete from raw.experiments where experiment_id = 'goes_on'", "an experiment was deleted"),
    (experiment("unknown", "null"), "ends at another time"),    # its users were assigned before it existed
    ("delete from raw.events where event_id = 'a1'", "deleted or replaced"),
    (f"delete from raw.events where event_id = 'a1'; {NEW}", "deleted or replaced"),            # as many as before
    ("delete from raw.assignments where user_id = 'ann' and experiment_id = 'ends'", "deleted or replaced"),
    (f"{NEW}, timestamp '2020-01-01' as loaded_at", "deleted or replaced"),                     # the clock went back
    (f"{NEW}, null::timestamp as loaded_at", "deleted or replaced"),
    ("insert into raw.assignments by name select 'cat' as user_id, null::timestamp as loaded_at", "deleted or replaced"),
])
def test_what_makes_dbt_start_over(built, dbt, capsys, change, reason):
    add(built, sql=[change])
    dbt_build.run_dbt("build", built)
    dbt_build.run_dbt("build", built)
    assert dbt.started_over == [reason is not None, False]      # and the next one can add again
    said = capsys.readouterr().out.splitlines()
    assert reason in said[0] if reason else said[0] == "Adding what is new since the last build."


def test_a_build_that_failed_can_not_be_added_to(built, dbt):
    dbt.result = 1
    dbt_build.run_dbt("build", built)
    dbt.result = 0
    dbt_build.run_dbt("run", built)
    dbt_build.run_dbt("build", built)
    assert dbt.started_over == [False, True, False]


def test_a_changed_model_makes_it_start_over(built, dbt, tmp_path, monkeypatch):
    copy = tmp_path / "project"
    shutil.copytree(dbt_build.DBT_DIR, copy, ignore=shutil.ignore_patterns("target", "logs"))
    monkeypatch.setattr(dbt_build, "DBT_DIR", copy)
    dbt_build.run_dbt("build", built)
    for changed in ("models/staging/stg_events.sql", "macros/safe_divide.sql", "dbt_project.yml"):
        (copy / changed).write_text((copy / changed).read_text() + "\n")
        dbt_build.run_dbt("build", built)
        dbt_build.run_dbt("build", built)
    assert dbt.started_over == [False] + [True, False] * 3


def test_it_starts_over_on_request(built, dbt):
    dbt_build.run_dbt("build", built, start_over=True)
    assert dbt.started_over == [True]


def test_only_testing_the_data_changes_nothing(built, dbt):
    add(built, sql=["delete from raw.events where event_id = 'a1'"])
    dbt_build.run_dbt("test", built)
    dbt_build.run_dbt("build", built)
    assert dbt.started_over == [False, True]


def test_data_that_arrives_during_a_build_makes_the_next_one_start_over(built, dbt):
    """Nobody knows whether dbt has seen it."""
    dbt.meanwhile = lambda: add(built, sql=[NEW])
    dbt_build.run_dbt("build", built)
    dbt.meanwhile = lambda: None
    dbt_build.run_dbt("build", built)
    dbt_build.run_dbt("build", built)
    assert dbt.started_over == [False, True, False]


def test_a_build_counts_even_if_the_warehouse_is_in_use_afterwards(built, dbt, monkeypatch):
    def in_use(*_, **__):
        raise WarehouseUnavailable("another program is using it")

    connect = db._connect
    dbt.meanwhile = lambda: monkeypatch.setattr(db, "_connect", in_use)
    assert dbt_build.run_dbt("build", built).returncode == 0
    dbt.meanwhile = lambda: None
    monkeypatch.setattr(db, "_connect", connect)
    dbt_build.run_dbt("build", built)
    assert dbt.started_over == [False, True]
