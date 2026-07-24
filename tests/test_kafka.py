"""Kafka path: serialization unit test (always runs) + a broker round-trip
integration test (skipped when no broker is reachable)."""
import uuid
from datetime import datetime

import pandas as pd
import pytest

from simulator import kafka_io

pytestmark = pytest.mark.filterwarnings("ignore")


def test_serialize_roundtrip_handles_datetime_and_none():
    rec = {
        "event_id": "e1", "user_id": "u1", "session_id": "s1",
        "event_type": "purchase", "page": "/p", "revenue": 12.5,
        "ts": datetime(2026, 6, 1, 10, 30), "device_type": "mobile",
        "country": "US", "is_bot": False, "received_at": datetime(2026, 6, 1, 10, 31),
    }
    back = kafka_io.deserialize(kafka_io.serialize(rec))
    assert back["event_id"] == "e1"
    assert back["revenue"] == 12.5
    assert back["is_bot"] is False
    assert back["ts"] == "2026-06-01T10:30:00"  # datetime -> ISO string

    # None revenue (non-purchase) must survive.
    rec2 = dict(rec, event_type="pageview", revenue=None)
    assert kafka_io.deserialize(kafka_io.serialize(rec2))["revenue"] is None


def _make_events(n: int) -> pd.DataFrame:
    now = datetime(2026, 6, 1, 12, 0)
    return pd.DataFrame({
        "event_id": [str(uuid.uuid4()) for _ in range(n)],
        "user_id": [f"u{i}" for i in range(n)],
        "session_id": [f"s{i}" for i in range(n)],
        "event_type": ["pageview"] * n,
        "page": ["/p"] * n,
        "revenue": [None] * n,
        "ts": [now] * n,
        "device_type": ["mobile"] * n,
        "country": ["US"] * n,
        "is_bot": [False] * n,
        "received_at": [now] * n,
    })


@pytest.mark.skipif(
    not kafka_io.broker_reachable(timeout=3),
    reason="no Kafka broker reachable (run `make up`)",
)
def test_broker_roundtrip_isolated_topic():
    topic = f"test-events-{uuid.uuid4().hex[:8]}"
    group = f"test-group-{uuid.uuid4().hex[:8]}"
    n = 50

    published = kafka_io.publish_events(_make_events(n), topic=topic)
    assert published == n

    consumed = list(
        kafka_io.consume_events(topic=topic, group_id=group, idle_timeout=6.0, max_records=n)
    )
    assert len(consumed) == n
    assert {c["event_type"] for c in consumed} == {"pageview"}
