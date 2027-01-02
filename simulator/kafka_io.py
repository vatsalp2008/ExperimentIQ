"""Kafka plumbing for the streaming path (Phase 3).

Isolated here so the rest of the platform never imports confluent-kafka unless
the Kafka path is actually used (the DuckDB path stays zero-dependency).

Topic: ``raw-events``. Events are published as JSON keyed by user_id (so all of
a user's events land in the same partition, preserving per-user order). The
consumer batches messages and appends them to ``raw.events`` in DuckDB.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Iterable, Iterator

import pandas as pd

BOOTSTRAP = os.environ.get("EXPERIMENTIQ_KAFKA_BOOTSTRAP", "localhost:9092")
EVENTS_TOPIC = "raw-events"

# Columns of raw.events (see warehouse/schema.sql).
EVENT_COLUMNS = [
    "event_id", "user_id", "session_id", "event_type", "page",
    "revenue", "ts", "device_type", "country", "is_bot", "received_at",
    "load_time_ms", "is_error",
]


def _default(o):
    if isinstance(o, datetime):
        return o.isoformat()
    if isinstance(o, pd.Timestamp):
        return o.isoformat()
    if o is pd.NA:
        return None
    raise TypeError(f"not JSON-serializable: {type(o)}")


def serialize(record: dict) -> bytes:
    return json.dumps(record, default=_default).encode("utf-8")


def deserialize(payload: bytes) -> dict:
    return json.loads(payload.decode("utf-8"))


def records_to_frame(records: Iterable[dict]) -> pd.DataFrame:
    """Rebuild the typed events frame from consumed JSON records.

    JSON has no timestamps, so ``ts`` and ``received_at`` arrive as text.
    """
    df = pd.DataFrame(records, columns=EVENT_COLUMNS)
    df["ts"] = pd.to_datetime(df["ts"], format="ISO8601")
    df["received_at"] = pd.to_datetime(df["received_at"], format="ISO8601")
    for number in ("revenue", "load_time_ms"):
        df[number] = pd.to_numeric(df[number], errors="coerce")
    df["is_bot"] = df["is_bot"].astype(bool)
    df["is_error"] = df["is_error"].astype("boolean")       # can be missing
    return df


def make_producer():
    from confluent_kafka import Producer

    return Producer({
        "bootstrap.servers": BOOTSTRAP,
        "linger.ms": 20,
        "compression.type": "lz4",
        "enable.idempotence": True,
    })


def make_consumer(group_id: str = "experimentiq-loader"):
    from confluent_kafka import Consumer

    return Consumer({
        "bootstrap.servers": BOOTSTRAP,
        "group.id": group_id,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": True,
    })


def broker_reachable(timeout: float = 5.0) -> bool:
    """True if a broker responds to a metadata request within ``timeout``."""
    try:
        from confluent_kafka.admin import AdminClient

        md = AdminClient({"bootstrap.servers": BOOTSTRAP}).list_topics(timeout=timeout)
        return md is not None
    except Exception:
        return False


def publish_events(df: pd.DataFrame, topic: str = EVENTS_TOPIC, flush_every: int = 5000) -> int:
    """Publish an events DataFrame to ``topic``. Returns count."""
    producer = make_producer()
    records = df[EVENT_COLUMNS].to_dict(orient="records")
    for i, rec in enumerate(records):
        producer.produce(
            topic,
            key=str(rec["user_id"]),
            value=serialize(rec),
        )
        if (i + 1) % flush_every == 0:
            producer.poll(0)
    producer.flush()
    return len(records)


def consume_events(
    topic: str = EVENTS_TOPIC,
    group_id: str = "experimentiq-loader",
    idle_timeout: float = 5.0,
    max_records: int | None = None,
) -> Iterator[dict]:
    """Yield event records from ``topic`` until ``idle_timeout`` s pass with no
    new messages (i.e. the stream is drained)."""
    consumer = make_consumer(group_id)
    consumer.subscribe([topic])
    import time

    yielded = 0
    last_msg = time.time()
    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None:
                if time.time() - last_msg > idle_timeout:
                    break
                continue
            if msg.error():
                continue
            last_msg = time.time()
            yield deserialize(msg.value())
            yielded += 1
            if max_records and yielded >= max_records:
                break
    finally:
        consumer.close()
