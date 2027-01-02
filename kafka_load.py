"""From Kafka into the warehouse: `python cli.py kafka-consume`.

Nothing gets lost. A message counts as read only once the warehouse has stored it. If this
program stops in between, Kafka delivers it again next time. What arrives twice counts
once: the models keep one event per id (stg_events.sql), and an assignment that the
warehouse has already is left out here.

Only one program at a time can write to the warehouse, so there is nothing to share out
between several readers. This one reads all partitions itself instead of joining a consumer
group. So it starts right away, where a group would first wait for a member that crashed.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import duckdb
import pandas as pd
from confluent_kafka import Consumer, KafkaException, Message, TopicPartition

import db
import kafka_io
from assignment_service.sync import add_missing
from dbt_build import run_dbt_build
from event_import import first_problem, n_of, typed_events
from simulator.sink import insert
from table_files import VALUE_MACROS

_READER = "experimentiq-loader"     # Kafka remembers under this name how far we got
_BATCH = 250_000                    # enough for DuckDB to use more than one core
_TIMEOUT_S = 5

# The fields of a message. Of an event, the first four are needed.
_EVENT_FIELDS = [
    "event_id", "user_id", "event_type", "ts", "session_id", "page", "revenue",
    "device_type", "country", "is_bot", "received_at", "load_time_ms", "is_error",
]
_ASSIGNMENT_FIELDS = [
    "assignment_id", "experiment_id", "user_id", "variant", "assigned_at", "eligibility",
]

# What else can be wrong with an event, besides what can be wrong with one in a file.
_MORE_EVENT_CHECKS = [
    ("no event id", "event_id is null", "null"),
    ("an event that is not known here",
     "event_type not in ('pageview', 'click', 'add_to_cart', 'purchase')", "null"),
]
_ASSIGNMENT_CHECKS = [
    ("no experiment", "experiment_id is null", "null"),
    ("no user", "user_id is null", "null"),
    ("a group that is neither control nor treatment",
     "variant is null or variant not in ('control', 'treatment')", "null"),
    ("no time, or one that can''t be read", "assigned_at is null", "null"),
]


@dataclass
class Loaded:
    n_events: int = 0
    n_assignments: int = 0
    # Messages that were left out: what is wrong -> how many, and one of them.
    problems: dict[str, tuple[int, str]] = field(default_factory=dict)

    @property
    def n_stored(self) -> int:
        return self.n_events + self.n_assignments

    def left_out(self, why: str, count: int, example: str) -> None:
        before, example = self.problems.get(why, (0, example))
        self.problems[why] = (before + count, example)

    def __str__(self) -> str:
        return "\n".join([
            f"{n_of(self.n_events, 'event')} and {n_of(self.n_assignments, 'assignment')}.",
            *(f"Left out: {n_of(count, 'message')} because of {why}. For example: {example[:300]}"
              for why, (count, example) in sorted(self.problems.items(), key=lambda p: -p[1][0])),
        ])


class Loader:
    """Goes on where the last one stopped. Use it in a ``with`` block."""

    @kafka_io.explained()
    def __enter__(self) -> Loader:
        kafka_io.create_topics()
        self._consumer = Consumer({
            "bootstrap.servers": kafka_io.KAFKA_BOOTSTRAP,
            "group.id": _READER,
            "log_level": 3,                         # errors only, not every interruption
            "enable.auto.commit": False,            # we say when something is stored
            "auto.offset.reset": "earliest",
            "queued.min.messages": 1_000_000,       # or it pauses for a second after every batch
            "fetch.wait.max.ms": 50,
        })
        topics = self._consumer.list_topics(timeout=_TIMEOUT_S).topics
        partitions = [
            TopicPartition(topic, number)
            for topic in (kafka_io.EVENTS, kafka_io.ASSIGNMENTS) for number in topics[topic].partitions
        ]
        self._next = self._read_so_far(partitions)
        for partition in self._next:
            first, end = self._ends(partition)
            if not first <= partition.offset <= end:    # never read before, or deleted since
                partition.offset = first
        self._consumer.assign(self._next)
        return self

    def __exit__(self, *_) -> None:
        self._consumer.close()

    @kafka_io.explained()
    def load(self) -> Loaded:
        """Store everything that is in the topics at this moment."""
        loaded = Loaded()
        for messages in self._up_to_now():
            _store(messages, loaded)
            self._consumer.commit(asynchronous=False)
        return loaded

    def _up_to_now(self) -> Iterator[list[Message]]:
        ends = [self._ends(partition)[1] for partition in self._next]
        while True:
            for known, read in zip(self._next, self._consumer.position(self._next), strict=True):
                known.offset = max(known.offset, read.offset)   # negative before the first message
            n_left = sum(max(0, end - p.offset) for p, end in zip(self._next, ends, strict=True))
            if not n_left:
                return
            messages = self._consumer.consume(min(n_left, _BATCH), timeout=_TIMEOUT_S)
            for error in filter(None, (m.error() for m in messages)):
                raise KafkaException(error)
            if not messages:        # the rest is not for us, such as marks of a transaction
                return
            yield messages

    def _read_so_far(self, partitions: list[TopicPartition]) -> list[TopicPartition]:
        for _ in range(20):
            try:
                return self._consumer.committed(partitions, timeout=_TIMEOUT_S)
            except KafkaException as e:     # Kafka has just been started, and is not ready for this
                error = e
                time.sleep(0.5)
        raise error

    def _ends(self, partition: TopicPartition) -> tuple[int, int]:
        return self._consumer.get_watermark_offsets(partition, timeout=_TIMEOUT_S)


def follow(every_s: float, tell: Callable[[str], None]) -> None:
    """Keep loading, and rebuild the models whenever there is something new."""
    build = True            # something may have been loaded before, and not built
    while True:
        try:
            with Loader() as loader:
                while True:
                    next_round = time.monotonic() + every_s
                    loaded = loader.load()
                    if loaded != Loaded():
                        tell(f"Loaded {loaded}")
                    build = build or loaded.n_stored > 0
                    if build:
                        started = time.monotonic()
                        run_dbt_build(db.DUCKDB_PATH)
                        tell(f"The results are up to date ({time.monotonic() - started:.1f} s).")
                        build = False
                    time.sleep(max(0.0, next_round - time.monotonic()))
        except (kafka_io.KafkaUnavailable, db.WarehouseUnavailable) as e:
            # A new loader begins with the first message that is not stored yet.
            tell(f"{e} Trying again in {every_s:g} seconds.")
            build = True
            time.sleep(every_s)


def _store(messages: list[Message], loaded: Loaded) -> None:
    """Everything that can be used, in one transaction."""
    rows = pd.DataFrame({  # noqa: F841 - the next statements read it
        "topic": [m.topic() for m in messages],
        "message": [(m.value() or b"").decode(errors="replace") for m in messages],
        "sent_ms": [m.timestamp()[1] for m in messages],
    })
    with duckdb.connect() as con:
        con.execute("set TimeZone = 'UTC'")
        con.execute(VALUE_MACROS)
        con.execute("create table messages as from rows")
        con.execute("create table events as " + typed_events(
            f"select *, event_type as event from ({_fields(kafka_io.EVENTS, _EVENT_FIELDS)})",
            more_checks=_MORE_EVENT_CHECKS))
        con.execute(f"""
            create table assignments as
            with typed as (
                select * replace (read_time(assigned_at, null) as assigned_at)
                from ({_fields(kafka_io.ASSIGNMENTS, _ASSIGNMENT_FIELDS)})
            )
            select *, {first_problem(_ASSIGNMENT_CHECKS)} as problem from typed
        """)
        for why, count, example in con.execute("""
            select why, count(*), any_value(message) from (
                select problem.what as why, message from events
                union all select problem.what, message from assignments
            ) where why is not null group by 1
        """).fetchall():
            loaded.left_out(why, count, example)
        events = con.execute(f"""
            select {", ".join(_EVENT_FIELDS)} from (
                select * replace (
                    coalesce(is_bot, false) as is_bot,
                    coalesce(received_at, make_timestamp(1000 * sent_ms)) as received_at
                ) from events where problem is null)
        """).df()
        assignments = con.execute(f"""
            select {", ".join(_ASSIGNMENT_FIELDS)} from assignments where problem is null
        """).df()
    with db.write_conn() as warehouse:
        count, example = warehouse.execute(
            "select count(*), any_value(experiment_id) from assignments "
            "anti join raw.experiments using (experiment_id)").fetchall()[0]
        if count:
            loaded.left_out("an experiment that is not in the warehouse", count, example)
        loaded.n_events += insert(warehouse, "events", events)
        loaded.n_assignments += add_missing(warehouse, assignments)


def _fields(topic: str, names: list[str]) -> str:
    """SQL for the messages of a topic with their fields, all of them still as text."""
    layout = json.dumps({name: "VARCHAR" for name in names})
    # NA is a country, Namibia. In any other field it means that there is nothing.
    values = ", ".join(name if name == "country" else f"or_null({name}) as {name}" for name in names)
    return (f"select message, sent_ms, {values} from (select message, sent_ms, "
            f"unnest(try(from_json(message, '{layout}'))) from messages where topic = '{topic}')")
