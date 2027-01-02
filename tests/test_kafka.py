"""Kafka path: serialization (always runs) + a real round trip (needs a broker)."""
import uuid
from datetime import datetime

import pandas as pd

from simulator import kafka_io
from simulator.ecommerce_simulator import SimConfig, build_assignments, generate_events
from simulator.user_profiles import generate_users


def test_serialize_roundtrip_handles_datetime_and_none():
    rec = {
        "event_id": "e1", "user_id": "u1", "session_id": "s1",
        "event_type": "purchase", "page": "/p", "revenue": 12.5,
        "ts": datetime(2026, 6, 1, 10, 30), "device_type": "mobile",
        "country": "US", "is_bot": False, "received_at": datetime(2026, 6, 1, 10, 31),
        "load_time_ms": None, "is_error": pd.NA,
    }
    back = kafka_io.deserialize(kafka_io.serialize(rec))
    assert back["event_id"] == "e1"
    assert back["revenue"] == 12.5
    assert back["is_bot"] is False
    assert back["ts"] == "2026-06-01T10:30:00"  # datetime -> ISO string
    assert back["is_error"] is None

    # None revenue (non-purchase) must survive.
    rec2 = dict(rec, event_type="pageview", revenue=None)
    assert kafka_io.deserialize(kafka_io.serialize(rec2))["revenue"] is None


def test_events_come_back_from_the_broker_unchanged(kafka):
    """Same events out as in, so the streamed path gives the same readout as
    loading DuckDB directly. The topic is unique, so runs can't see each other."""
    cfg = SimConfig(n_users=300, n_days=5)
    users = generate_users(cfg.n_users)
    sent = generate_events(users, build_assignments(users, cfg), cfg)
    run = uuid.uuid4().hex[:8]
    topic, group = f"test-events-{run}", f"test-group-{run}"

    assert kafka_io.publish_events(sent, topic=topic) == len(sent)
    received = kafka_io.records_to_frame(
        kafka_io.consume_events(
            topic=topic, group_id=group, idle_timeout=6.0, max_records=len(sent)
        )
    )

    def ordered(df):
        return df[kafka_io.EVENT_COLUMNS].sort_values("event_id", ignore_index=True)

    pd.testing.assert_frame_equal(ordered(received), ordered(sent), check_dtype=False)
