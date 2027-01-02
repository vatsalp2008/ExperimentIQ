"""Kafka: the topics, and how messages get in. kafka_load.py takes them out again.

Every message is a JSON object. Its fields are called like the columns of the table it
ends up in (see warehouse/schema.sql), and times are ISO 8601.

Kafka is optional. Only the commands with "kafka" in their name need it, and the assignment
service uses it if it is there.
"""
from __future__ import annotations

import socket
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

import duckdb
import pandas as pd
from confluent_kafka import KafkaError, KafkaException, Producer
from confluent_kafka.admin import AdminClient, NewTopic

from config import KAFKA_BOOTSTRAP

EVENTS = "raw-events"           # what users do
ASSIGNMENTS = "assignments"     # who is in which group

Message = tuple[str, str, str]  # topic, key, value. What has the same key stays in order.


class KafkaUnavailable(RuntimeError):
    def __init__(self, problem: str | None = None) -> None:
        super().__init__(
            problem or f"Kafka is not reachable at {KAFKA_BOOTSTRAP}. Start it with `make up`.")


@contextmanager
def explained():
    """Turn the errors of Kafka's client into one that says what happened."""
    try:
        yield
    except KafkaException as e:
        raise KafkaUnavailable(f"Kafka has a problem: {e.args[0].str()}.") from e


def is_up() -> bool:
    """Does anybody answer at the address? Kafka's own client would print several errors a
    second while nobody does, so ask before using it."""
    for address in KAFKA_BOOTSTRAP.split(","):
        host, _, port = address.rpartition(":")
        try:
            socket.create_connection((host, int(port)), timeout=1).close()
            return True
        except (OSError, ValueError):       # ValueError: the address is empty, so Kafka is off
            pass
    return False


@explained()
def create_topics() -> None:
    """Create those that don't exist yet. With one partition, everything stays in order,
    and there is only one program that reads them."""
    if not is_up():
        raise KafkaUnavailable
    admin = AdminClient({"bootstrap.servers": KAFKA_BOOTSTRAP})     # has to live until all is done
    created = admin.create_topics([NewTopic(name, num_partitions=1) for name in (EVENTS, ASSIGNMENTS)])
    for answer in created.values():
        try:
            answer.result()
        except KafkaException as e:
            if e.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise


class Sender:
    """Puts messages into Kafka. Only when ``flush`` returns, it has all of them."""

    def __init__(self, timeout_s: float = 30) -> None:
        if not is_up():
            raise KafkaUnavailable
        self._timeout_s = timeout_s
        self._errors: list[KafkaError] = []
        self._producer = Producer({
            "bootstrap.servers": KAFKA_BOOTSTRAP,
            "log_level": 3,                         # errors only, not every second attempt
            "compression.type": "lz4",
            "enable.idempotence": True,             # a second attempt makes no duplicates
            "message.timeout.ms": int(1000 * timeout_s),
            "delivery.report.only.error": True,
            "on_delivery": lambda error, _: self._errors.append(error),
        })

    def send(self, topic: str, key: str, value: str) -> None:
        while True:
            try:
                self._producer.produce(topic, value, key)
                return
            except BufferError:             # we are faster than Kafka
                self.wait(0.1)

    def wait(self, seconds: float) -> None:
        """Let Kafka catch up, and hear from it if something went wrong."""
        self._producer.poll(seconds)
        if self._errors:
            raise KafkaUnavailable(f"Kafka didn't take every message: {self._errors[0].str()}.")

    def flush(self) -> None:
        # After the timeout, whatever could not be delivered counts as an error.
        self._producer.flush(self._timeout_s + 5)
        self.wait(0)


def publish(messages: Iterable[Message], rate: float | None = None) -> int:
    """Send messages, no more than ``rate`` per second. Returns how many there were."""
    sender = Sender()
    burst = max(1, int((rate or 0) / 100))      # sleeping is not exact enough for every single one
    start, n = time.monotonic(), 0
    for topic, key, value in messages:
        if rate and n % burst == 0:
            while (early := start + n / rate - time.monotonic()) > 0:
                sender.wait(early)          # can return before the time is over
        sender.send(topic, key, value)
        n += 1
    sender.flush()
    return n


def in_order(assignments: pd.DataFrame, events: pd.DataFrame) -> Iterator[Message]:
    """Rows of both tables as messages, in the order in which they arrived."""
    def iso(column: str) -> str:
        return f"strftime({column}, '%Y-%m-%dT%H:%M:%S.%fZ') as {column}"   # sorts like the time

    with duckdb.connect() as con:
        con.execute(f"""
            select topic, user_id, value from (
                select $assignments as topic, user_id, assigned_at as arrived_at, to_json(a) as value
                from (select * replace ({iso("assigned_at")}, eligibility::json as eligibility)
                      from assignments) a
                union all
                select $events, user_id, received_at, to_json(e)
                from (select * replace ({iso("ts")}, {iso("received_at")}) from events) e
            ) order by arrived_at
        """, {"assignments": ASSIGNMENTS, "events": EVENTS})
        while rows := con.fetchmany(10_000):
            yield from rows
