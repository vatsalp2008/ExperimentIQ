"""Consistent hashing for user -> variant assignment.

Why consistent hashing (not random.random()):
    - Deterministic: the same (experiment_id, user_id) always maps to the same
      bucket, so a user never flips variants across sessions or service restarts.
      Only a new traffic split can do that, which is why log.py keeps every answer.
    - Stateless: any node computes the same answer without asking another one. This
      is how Airbnb/Statsig-style assignment works.
    - Independent per experiment: salting the hash with experiment_id means a
      user's bucket in one experiment is uncorrelated with another (avoids
      carryover bias when a user is in many experiments).

The hash maps to a uniform float in [0, 1). A user goes to 'treatment' iff that
float < traffic_split, else 'control'.
"""
from __future__ import annotations

import hashlib

# 2**64, used to normalize the top 64 bits of the digest into [0, 1).
_UINT64 = 1 << 64


def bucket(experiment_id: str, user_id: str) -> float:
    """Return a stable, uniform float in [0, 1) for this user+experiment."""
    key = f"{experiment_id}:{user_id}".encode("utf-8")
    digest = hashlib.md5(key).digest()
    # Take the first 8 bytes as a big-endian unsigned 64-bit int, normalize.
    value = int.from_bytes(digest[:8], "big")
    return value / _UINT64


def assign_variant(experiment_id: str, user_id: str, traffic_split: float) -> str:
    """Assign 'treatment' or 'control'.

    traffic_split is the fraction of eligible users routed to treatment
    (0.0-1.0). A 50/50 test uses 0.5.
    """
    if not 0.0 <= traffic_split <= 1.0:
        raise ValueError(f"traffic_split must be in [0, 1], got {traffic_split}")
    return "treatment" if bucket(experiment_id, user_id) < traffic_split else "control"
