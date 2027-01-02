"""Every new assignment reaches Kafka, however often one of the two sides is away.

Needs Postgres, Redis and Kafka, all started by `make up`.
"""
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

import db
import kafka_io
import kafka_load
from assignment_service import publisher as publisher_module
from assignment_service import sync
from assignment_service.log import AssignmentLog, LogUnavailable
from assignment_service.publisher import Publisher
from config import POSTGRES_URL
from kafka_io import KafkaUnavailable
from test_assignment_service import _ask, _start_experiment, api, service  # noqa: F401 - fixtures

SETTLED_S = 15


@pytest.fixture
def log(postgres):
    with AssignmentLog() as log:
        yield log


@pytest.fixture
def experiment(api):  # noqa: F811
    return _start_experiment(api)


@pytest.fixture
def impatient(monkeypatch):
    monkeypatch.setattr(publisher_module, "_EVERY_S", 0.02)
    monkeypatch.setattr(publisher_module, "_AFTER_A_PROBLEM_S", 0.05)


def _assign(log, users, experiment_id="exp"):
    for user in users:
        log.assign(experiment_id, user, 0.5, {"country": "US"})


def _wait_until(condition):
    deadline = time.monotonic() + SETTLED_S
    while not condition():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.02)


def _stored(experiment_id):
    with db.read_conn() as con:
        return con.execute(
            "select user_id, variant, assigned_at, eligibility->>'country' from raw.assignments "
            "where experiment_id = ? order by user_id", [experiment_id]).fetchall()


def _load():
    with kafka_load.Loader() as loader:
        return loader.load()


# --- From the service into the warehouse --------------------------------------
def test_both_ways_into_the_warehouse_give_the_same(
    kafka, impatient, service, experiment, warehouse_copy,  # noqa: F811
):
    for user in ("alice", "bob"):
        assert _ask(service, experiment, user, country="US").status_code == 201
    _wait_until(lambda: service.get("/health").json()["unpublished"] == 0)
    assert service.get("/health").json()["kafka"] is True
    assert _load().n_assignments == 2
    through_kafka = _stored(experiment)
    assert sync.copy_to_warehouse() == 0                    # it has them already
    with db.write_conn() as con:
        con.execute("delete from raw.assignments where experiment_id = ?", [experiment])
    assert sync.copy_to_warehouse() == 2
    assert _stored(experiment) == through_kafka
    assert [row[0] for row in through_kafka] == ["alice", "bob"]


def test_without_kafka_they_wait_and_nobody_notices(
    kafka, impatient, service, experiment, monkeypatch,  # noqa: F811
):
    there = kafka_io.KAFKA_BOOTSTRAP
    monkeypatch.setattr(kafka_io, "KAFKA_BOOTSTRAP", "127.0.0.1:1")
    assert _ask(service, experiment, "alice").status_code == 201
    time.sleep(0.2)
    health = service.get("/health").json()
    assert (health["status"], health["kafka"], health["unpublished"]) == ("ok", False, 1)
    monkeypatch.setattr(kafka_io, "KAFKA_BOOTSTRAP", there)
    _wait_until(lambda: service.get("/health").json()["unpublished"] == 0)
    assert _load().n_assignments == 1


# --- None is forgotten, and none is sent twice without need --------------------
def test_more_than_one_batch(kafka, log, experiment, monkeypatch):  # noqa: F811
    monkeypatch.setattr(publisher_module, "_BATCH", 10)
    _assign(log, [f"u{i}" for i in range(25)], experiment)
    Publisher(log).publish()
    assert log.count_unpublished() == 0
    assert _load().n_assignments == 25


def test_what_could_not_be_sent_stays_on_the_list(log, impatient, monkeypatch, caplog):
    """And the thread goes on, whatever the problem was."""
    _assign(log, ["alice", "bob"])
    sent, problems = [], [KafkaUnavailable("Kafka didn't take every message."), RuntimeError("new")]

    class Sender:
        def __init__(self, timeout_s):
            self._messages = []

        def send(self, topic, key, value):
            self._messages.append(key)

        def flush(self):
            if problems:
                raise problems.pop(0)
            sent.extend(self._messages)
            self._messages.clear()

    monkeypatch.setattr(kafka_io, "is_up", lambda: True)
    monkeypatch.setattr(kafka_io, "Sender", Sender)
    with Publisher(log):
        _wait_until(lambda: log.count_unpublished() == 0)
    assert sorted(sent) == ["alice", "bob"]
    waiting = [r.message for r in caplog.records if "still waiting" in r.message]
    assert len(waiting) == 2 and "didn't take every message" in waiting[0] and "new" in waiting[1]


def test_two_workers_share_the_work(log, monkeypatch):
    """While one is sending, the other one takes other assignments instead of the same."""
    _assign(log, [f"u{i}" for i in range(20)])
    sent, both_have_some = [], threading.Barrier(2, timeout=SETTLED_S)

    def send(assignments):
        both_have_some.wait()
        sent.extend(a.user_id for a in assignments)

    workers = [threading.Thread(target=log.publish, args=(send, 10)) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert Counter(sent) == {f"u{i}": 1 for i in range(20)}
    assert log.count_unpublished() == 0


def test_the_oldest_ones_go_first(log):
    _assign(log, ["second", "third", "first"])
    with psycopg.connect(POSTGRES_URL) as con:
        con.execute("update assignments set assigned_at = now() - interval '1 hour' "
                    "where user_id = 'first'")
    sent = []
    while log.publish(lambda batch: sent.extend(a.user_id for a in batch), 1):
        pass
    assert sent == ["first", "second", "third"]


def test_assigning_goes_on_while_others_are_being_sent(log):
    """Nobody waits for Kafka, not even a second request for a user who is being sent."""
    _assign(log, ["alice"])

    def send(_):
        pool = ThreadPoolExecutor(2)
        requests = [pool.submit(log.assign, "exp", user, 0.5, {}) for user in ("alice", "bob")]
        pool.shutdown(wait=False)
        assert [r.result(timeout=5)[1] for r in requests] == [False, True]      # is it new?

    assert log.publish(send, 10) == 1
    assert log.count_unpublished() == 1


def test_it_recovers_when_postgres_was_restarted(log, impatient, monkeypatch):
    monkeypatch.setattr(kafka_io, "is_up", lambda: True)
    monkeypatch.setattr(Publisher, "publish", lambda self: self._log.publish(lambda _: None, 10))
    with Publisher(log):
        with psycopg.connect(POSTGRES_URL) as con:
            con.execute("select pg_terminate_backend(pid) from pg_stat_activity "
                        "where datname = current_database() and pid <> pg_backend_pid()")
        for _ in range(5):                  # a connection that was cut is found out by using it
            try:
                _assign(log, ["alice"])
                break
            except LogUnavailable:
                pass
        _wait_until(lambda: log.count_unpublished() == 0)


def test_stopping_does_not_wait_for_the_next_round(log, monkeypatch):
    monkeypatch.setattr(publisher_module, "_EVERY_S", 60)
    with Publisher(log):
        time.sleep(0.1)
        start = time.monotonic()
    assert time.monotonic() - start < 2
