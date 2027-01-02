"""The way through Kafka: nothing gets lost, and nothing counts twice.

Needs Kafka, started by `make up`, except for the tests about what happens without it.
"""
import json
import socket
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from confluent_kafka import Consumer, TopicPartition
from confluent_kafka.admin import AdminClient
from typer.testing import CliRunner

import cli
import db
import experiment_data
import kafka_io
import kafka_load
from dbt_build import DbtBuildError, run_dbt_build
from kafka_io import KafkaUnavailable
from kafka_load import Loaded, Loader

EXPERIMENT = "streamed"


@pytest.fixture
def experiment(warehouse_copy):
    """A warehouse with the demo, and with an experiment that has no data yet."""
    with db.write_conn() as con:
        con.execute(
            "insert into raw.experiments by name select ? as experiment_id, 'Streamed' as name, "
            "'purchase_rate' as primary_metric, ['ctr'] as guardrail_metrics, "
            "0.5 as traffic_split, 0.1 as min_effect, 'draft' as status", [EXPERIMENT])
    return EXPERIMENT


def _rows(sql, *parameters):
    with db.read_conn() as con:
        return con.execute(sql, parameters).fetchall()


def _load() -> Loaded:
    with Loader() as loader:
        return loader.load()


def _event(event_id, user_id="ann", **fields):
    event = {"event_id": event_id, "user_id": user_id, "event_type": "click",
             "ts": "2026-06-10T10:00:00Z", **fields}
    return kafka_io.EVENTS, user_id, json.dumps(event)


def _assignment(user_id, experiment_id=EXPERIMENT, **fields):
    assignment = {"assignment_id": f"id of {user_id}", "experiment_id": experiment_id,
                  "user_id": user_id, "variant": "control", "assigned_at": "2026-06-01T00:00:00Z",
                  "eligibility": {"country": "US"}, **fields}
    return kafka_io.ASSIGNMENTS, user_id, json.dumps(assignment)


# --- The same data, whichever way it takes ------------------------------------
def test_what_goes_through_kafka_arrives_unchanged(kafka, experiment):
    sent = {}

    def send(assignments, events):
        sent.update(assignments=assignments, events=events)
        messages = list(kafka_io.in_order(assignments, events))
        assert kafka_io.publish(messages) == len(assignments) + len(events)
        # Everybody is assigned before their first event.
        assert {topic for topic, *_ in messages[:len(assignments)]} == {kafka_io.ASSIGNMENTS}
        arrival = [json.loads(value)["received_at"] for *_, value in messages[len(assignments):]]
        assert arrival == sorted(arrival)

    loaded = experiment_data.load(experiment, n_users=1_000, n_days=7, send=send)
    users = _rows("select count(*) from raw.user_covariates where user_id like 'streamed%'")
    assert users == [(1_000,)]                                       # known from the start
    assert _rows("select count(*) from raw.assignments where experiment_id = ?", experiment) == [(0,)]

    assert _load() == Loaded(n_events=loaded.n_events, n_assignments=1_000)
    assert _load() == Loaded()
    with db.read_conn() as con:
        for table, key in (("events", "event_id"), ("assignments", "assignment_id")):
            stored = con.execute(
                f"select * exclude (loaded_at) from raw.{table} where user_id like 'streamed%'").df()
            if table == "assignments":
                stored["eligibility"] = stored["eligibility"].map(json.loads)
                sent[table]["eligibility"] = sent[table]["eligibility"].map(json.loads)
            pd.testing.assert_frame_equal(
                *(df.sort_values(key, ignore_index=True) for df in (stored, sent[table])),
                check_dtype=False)
    status, start, end = _rows(
        "select status, start_date, end_date from raw.experiments where experiment_id = ?", experiment)[0]
    assert (status, end - start) == ("running", timedelta(days=7))


# --- Nothing gets lost --------------------------------------------------------
class Crash(Exception):
    pass


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_loader_that_crashes_loses_nothing(kafka, experiment, monkeypatch, tmp_path, when):
    """Before or after it has stored the second of three batches."""
    kafka_io.publish([_assignment("ann", assigned_at="2026-06-01T00:00:00Z")])
    kafka_io.publish(_event(f"e{i}") for i in range(250))
    monkeypatch.setattr(kafka_load, "_BATCH", 100)
    store, batches = kafka_load._store, []

    def crash(messages, loaded):
        batches.append(len(messages))
        if len(batches) == 2 and when == "before":
            raise Crash
        store(messages, loaded)
        if len(batches) == 2:
            raise Crash

    with monkeypatch.context() as m:
        m.setattr(kafka_load, "_store", crash)
        with pytest.raises(Crash):
            _load()
    loaded = _load()
    assert loaded.n_events + loaded.n_assignments in (151, 150)     # the assignment may be known
    assert _load() == Loaded()

    stored = Counter(e for (e,) in _rows("select event_id from raw.events where user_id = 'ann'"))
    assert set(stored) == {f"e{i}" for i in range(250)}
    assert max(stored.values()) == (1 if when == "before" else 2)   # it came a second time
    if when == "after":
        run_dbt_build(db.DUCKDB_PATH, work_dir=tmp_path)
        assert _rows("select clicks from experiment_metrics where user_id = 'ann'") == [(250,)]


def test_it_ends_even_if_there_is_always_more(kafka, experiment, monkeypatch):
    """Otherwise a busy stream would never let it get to building the models."""
    kafka_io.publish([_event("first")])
    store, batches = kafka_load._store, []

    def meanwhile(messages, loaded):
        batches.append(1)
        assert len(batches) < 5, "it goes on for ever"
        kafka_io.publish([_event("second")])
        store(messages, loaded)

    monkeypatch.setattr(kafka_load, "_store", meanwhile)
    with Loader() as loader:
        assert loader.load().n_events == 1
        monkeypatch.setattr(kafka_load, "_store", store)
        assert loader.load().n_events == 1
        assert loader.load() == Loaded()


def test_it_finds_the_rest_when_its_place_is_gone(kafka, experiment):
    """Kafka keeps messages for a week, and a reader can be away for longer. Or somebody has
    emptied Kafka, and the topic starts at zero again."""
    kafka_io.publish([_event("read")])
    assert _load().n_events == 1
    kafka_io.publish([_event("deleted"), _event("still there")])
    admin = AdminClient({"bootstrap.servers": kafka_io.KAFKA_BOOTSTRAP})
    for answer in admin.delete_records([TopicPartition(kafka_io.EVENTS, 0, 2)]).values():
        answer.result()
    start = time.monotonic()
    assert _load().n_events == 1
    assert time.monotonic() - start < 4         # it doesn't wait for the one that was deleted
    assert _rows("select count(*) from raw.events where event_id = 'still there'") == [(1,)]

    consumer = Consumer({"bootstrap.servers": kafka_io.KAFKA_BOOTSTRAP, "group.id": kafka_load._READER})
    consumer.commit(offsets=[TopicPartition(kafka_io.EVENTS, 0, 1_000)], asynchronous=False)
    consumer.close()
    assert _load().n_events == 1                # everything that is there


# --- What is in a message -----------------------------------------------------
def test_an_event_needs_only_four_fields(kafka, experiment):
    before = datetime.now(timezone.utc).replace(tzinfo=None)
    kafka_io.publish([_event("e1")])
    assert _load() == Loaded(n_events=1)
    (*event, received_at), = _rows(
        "select user_id, event_type, ts, is_bot, session_id, revenue, is_error, received_at "
        "from raw.events where event_id = 'e1'")
    assert event == ["ann", "click", datetime(2026, 6, 10, 10), False, None, None, None]
    # Kafka knows when it got there.
    assert before - timedelta(seconds=1) < received_at < before + timedelta(seconds=30)


def test_values_are_read_like_those_in_a_file(kafka, experiment):
    kafka_io.publish([
        _event("offset", ts="2026-06-10T10:00:00+02:00", received_at="2026-06-10T08:00:30Z"),
        _event("no offset", ts="2026-06-10 10:00:00", received_at="2026-06-10T10:00:30"),
        _event("seconds", ts=1_781_085_600, is_bot="true"),
        _event("text", event_type="purchase", revenue="12.50", country="us", device_type="Mobile"),
        _event("nothing", event_type="purchase", revenue=float("nan"), country="NA", page="null",
               colour="red", session_id=7),
    ])
    assert _load() == Loaded(n_events=5)
    rows = {row[0]: row[1:] for row in _rows(
        "select event_id, ts::varchar, received_at::varchar, is_bot, revenue, country, device_type, "
        "page, session_id from raw.events where user_id = 'ann'")}
    assert rows["offset"][:2] == ("2026-06-10 08:00:00", "2026-06-10 08:00:30")
    assert rows["no offset"][:2] == ("2026-06-10 10:00:00", "2026-06-10 10:00:30")      # UTC
    assert (rows["seconds"][0], rows["seconds"][2]) == ("2026-06-10 10:00:00", True)
    assert rows["text"][3:6] == (12.5, "US", "mobile")
    assert rows["nothing"][3:] == (None, "NA", None, None, "7")


def test_messages_that_make_no_sense_are_counted_and_skipped(kafka, experiment, monkeypatch):
    monkeypatch.setattr(kafka_load, "_BATCH", 7)
    E, A = kafka_io.EVENTS, kafka_io.ASSIGNMENTS
    kafka_io.publish([
        _event("good"),
        (E, "x", "not JSON"), (E, "x", "[1]"), (E, "x", ""), _event(None),
        _event("e2", user_id=None), _event("e3", event_type=None), _event("e4", event_type="scroll"),
        _event("e5", ts=None), _event("e6", ts="soon"), _event("e7", ts="6/10/2026"),
        _event("e8", event_type="purchase", revenue="much"), _event("e9", is_bot="maybe"),
        (A, "x", "{"), _assignment(None), _assignment("bob", variant="blue"),
        _assignment("bob", variant=None), _assignment("bob", assigned_at="soon"),
        _assignment("bob", experiment_id="gone"), _assignment("cat"),
    ])
    loaded = _load()
    assert (loaded.n_events, loaded.n_assignments) == (1, 1)
    assert {why: count for why, (count, _) in loaded.problems.items()} == {
        "no event id": 4, "no user": 2, "no event name": 1, "an event that is not known here": 1,
        "no time": 1, "a time that can't be read": 2, "a revenue that is not a number": 1,
        "a bot that is neither yes nor no": 1, "no experiment": 1,
        "a group that is neither control nor treatment": 2, "no time, or one that can't be read": 1,
        "an experiment that is not in the warehouse": 1,
    }
    assert loaded.problems["an event that is not known here"][1].startswith('{"event_id": "e4"')
    assert str(loaded).startswith("1 event and 1 assignment.\nLeft out: 4 messages because of no event id.")
    assert "Left out: 1 message because of an event that is not known here. For example: " \
           '{"event_id": "e4"' in str(loaded)
    assert _load() == Loaded()                                      # not again every time


def test_an_assignment_that_arrives_again_is_left_out(kafka, experiment):
    kafka_io.publish([_assignment("ann"), _assignment("ann"), _assignment("bob")])
    assert _load() == Loaded(n_assignments=2)
    kafka_io.publish([_assignment("bob", variant="treatment"), _assignment("cat", eligibility=None)])
    assert _load() == Loaded(n_assignments=1)
    assert _rows("select user_id, variant, assigned_at::varchar, eligibility::varchar "
                 "from raw.assignments where experiment_id = ? order by 1", experiment) == [
        ("ann", "control", "2026-06-01 00:00:00", '{"country":"US"}'),
        ("bob", "control", "2026-06-01 00:00:00", '{"country":"US"}'),
        ("cat", "control", "2026-06-01 00:00:00", None),
    ]


# --- Sending ------------------------------------------------------------------
def test_it_keeps_to_the_rate(kafka):
    start = time.monotonic()
    assert kafka_io.publish((_event(f"e{i}") for i in range(900)), rate=1_000) == 900
    assert 0.85 < time.monotonic() - start < 5


def test_more_than_fits_into_the_queue_is_no_problem(kafka):
    assert kafka_io.publish(_event(f"e{i}") for i in range(150_000)) == 150_000


def test_without_kafka_it_says_what_to_do():
    for action in (kafka_io.create_topics, kafka_io.Sender, lambda: Loader().__enter__()):
        with pytest.raises(KafkaUnavailable, match="make up"):
            action()


def test_sending_into_nowhere_is_noticed(monkeypatch):
    """Something answers at the address, but it isn't Kafka."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        monkeypatch.setattr(kafka_io, "KAFKA_BOOTSTRAP", f"127.0.0.1:{server.getsockname()[1]}")
        sender = kafka_io.Sender(timeout_s=1)
        sender.send("topic", "key", "value")
        with pytest.raises(KafkaUnavailable, match="didn't take every message"):
            sender.flush()


# --- Keeping the results up to date -------------------------------------------
@pytest.fixture
def followed(kafka, experiment, monkeypatch):
    """Runs ``follow`` for as many rounds as there are steps. Each step happens between two
    rounds. Returns what it said, and the moments at which it built the models."""
    def run(*steps, build=lambda _: None):
        said, steps = [], list(steps)

        def sleep(seconds):
            if not steps:
                raise KeyboardInterrupt
            said.append("…")
            steps.pop(0)()

        def note_build(path):
            said.append("build")
            build(path)

        monkeypatch.setattr(kafka_load, "run_dbt_build", note_build)
        monkeypatch.setattr(
            kafka_load, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep))
        with pytest.raises(KeyboardInterrupt):
            kafka_load.follow(10, said.append)
        return [text.partition(" (")[0] for text in said]

    return run


def _nothing():
    pass


def test_following_builds_only_if_there_is_something_new(followed):
    assert followed(_nothing, lambda: kafka_io.publish([_event("e1"), _assignment("ann")]), _nothing,
                    lambda: kafka_io.publish([_event("e2", ts="soon")])) == [
        "build", "The results are up to date", "…",         # something may be loaded, but not built
        "…",
        "Loaded 1 event and 1 assignment.", "build", "The results are up to date", "…",
        "…",
        "Loaded 0 events and 0 assignments.\nLeft out: 1 message because of a time that can't be "
        'read. For example: {"event_id": "e2", "user_id": "ann", "event_type": "click", "ts": "soon"}',
    ]


def test_following_goes_on_when_the_warehouse_is_free_again(followed, monkeypatch):
    """What it had read but could not store comes again."""
    write_conn, attempts = db.write_conn, []

    def busy():
        attempts.append(1)
        if len(attempts) == 1:
            raise db.WarehouseUnavailable("Another program is using the warehouse.")
        return write_conn()

    monkeypatch.setattr(db, "write_conn", busy)
    kafka_io.publish([_event("e1")])
    assert followed(_nothing) == [
        "Another program is using the warehouse. Trying again in 10 seconds.", "…",
        "Loaded 1 event and 0 assignments.", "build", "The results are up to date",
    ]


def test_what_was_loaded_before_an_interruption_is_built_as_well(followed, monkeypatch):
    """The second batch fails. By the time it works, it brings nothing new."""
    monkeypatch.setattr(kafka_load, "_BATCH", 1)
    store, batches = kafka_load._store, []

    def interrupted(messages, loaded):
        batches.append(1)
        if len(batches) == 2:
            raise KafkaUnavailable("Kafka has a problem: it is gone.")
        store(messages, loaded)

    monkeypatch.setattr(kafka_load, "_store", interrupted)
    assert followed(lambda: kafka_io.publish([_event("e1"), _event("e2", ts="soon")]), _nothing) == [
        "build", "The results are up to date", "…",
        "Kafka has a problem: it is gone. Trying again in 10 seconds.", "…",
        "Loaded 0 events and 0 assignments.\nLeft out: 1 message because of a time that can't be "
        'read. For example: {"event_id": "e2", "user_id": "ann", "event_type": "click", "ts": "soon"}',
        "build", "The results are up to date",
    ]


def test_following_goes_on_when_kafka_is_back(followed, monkeypatch):
    there = kafka_io.KAFKA_BOOTSTRAP
    monkeypatch.setattr(kafka_io, "KAFKA_BOOTSTRAP", "127.0.0.1:1")
    said = followed(lambda: monkeypatch.setattr(kafka_io, "KAFKA_BOOTSTRAP", there))
    assert said == [
        "Kafka is not reachable at 127.0.0.1:1. Start it with `make up`. Trying again in 10 seconds.",
        "…", "build", "The results are up to date",
    ]


def test_following_stops_if_a_build_fails(kafka, experiment, monkeypatch):
    def fail(_):
        raise DbtBuildError("Completed with [1] error")

    monkeypatch.setattr(kafka_load, "run_dbt_build", fail)
    result = CliRunner().invoke(cli.app, ["kafka-consume", "--follow"])
    assert result.exit_code == 1 and "The dbt build failed: Completed with [1] error" in result.output


# --- The commands -------------------------------------------------------------
def _cli(*args):
    result = CliRunner().invoke(cli.app, args)
    return result.exit_code, " ".join(result.output.split())


def test_the_commands(kafka, experiment):
    produce = ("kafka-produce", experiment, "--users", "1000", "--days", "7")
    code, output = _cli(*produce, "--rate", "50000")
    assert code == 0 and "1,000 assignments" in output and "make kafka-consume" in output
    code, output = _cli("kafka-consume")
    assert code == 0 and "events and 1,000 assignments" in output and "make dbt-build" in output
    code, output = _cli("kafka-consume")
    assert code == 0 and "Loaded 0 events" in output and "make dbt-build" not in output

    code, output = _cli(*produce)
    assert code == 1 and "already has data from 1,000 users" in output and "--replace" in output
    assert _cli("kafka-produce", "nope") == (1, "Simulating 50,000 users over 21 days… unknown experiment 'nope'")
    assert _cli(*produce, "--replace")[0] == 0
    assert _rows("select count(*) from raw.assignments where experiment_id = ?", experiment) == [(0,)]


def test_the_commands_without_kafka(experiment):
    for args in (["kafka-produce", experiment], ["kafka-consume"]):
        code, output = _cli(*args)
        assert code == 1 and "make up" in output
    assert _rows("select status from raw.experiments where experiment_id = ?", experiment) == [("draft",)]


def test_ctrl_c_ends_following_without_an_error(monkeypatch):
    def interrupted(every, tell):
        raise KeyboardInterrupt

    monkeypatch.setattr(kafka_load, "follow", interrupted)
    code, output = _cli("kafka-consume", "--follow", "--every", "3")
    assert code == 0 and "every 3 seconds" in output and "Stopped." in output
