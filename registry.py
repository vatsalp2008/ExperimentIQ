"""Experiment registry helpers shared by the simulator (seeds v1) and the API
(publishes v2+). Kept tiny and dependency-free so both can import it."""
from __future__ import annotations

import hashlib
import json


def config_hash(
    name: str,
    hypothesis: str,
    primary_metric: str,
    guardrail_metrics: list[str],
    traffic_split: float,
    min_effect: float,
    status: str,
) -> str:
    """Stable md5 of the config fields. Identical config → identical hash, so a
    "publish" that changes nothing does not create a spurious new version."""
    payload = json.dumps(
        {
            "name": name,
            "hypothesis": hypothesis,
            "primary_metric": primary_metric,
            "guardrail_metrics": sorted(guardrail_metrics or []),
            "traffic_split": round(float(traffic_split), 6),
            "min_effect": round(float(min_effect), 6),
            "status": status,
        },
        sort_keys=True,
    )
    return hashlib.md5(payload.encode("utf-8")).hexdigest()
