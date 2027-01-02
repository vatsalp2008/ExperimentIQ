"""What an assignment depends on: the experiment's status, traffic split and rules.

They live in DuckDB. Reading them there takes about 8 ms, and while the models are
being rebuilt it takes until that is done. So Redis keeps a copy, which takes 0.3 ms.
A copy inside the process would be faster still, but the API could not clear it when
somebody stops an experiment, and every worker would have its own.

Redis is optional. Without it, every request reads the warehouse.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import TypeVar

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from assignment_service.eligibility import Targeting
from config import REDIS_URL
from db import read_conn

# Every change clears the copy (see registry.experiment_change), so this only limits how
# long it survives a change that goes around the registry, such as `make seed`.
_TTL_S = 60
# For a moment after a change nothing is cached. A request may have read the old
# settings just before, and would otherwise put them back.
_PAUSE_S = 5

_redis = redis.Redis.from_url(
    REDIS_URL, decode_responses=True,
    socket_connect_timeout=0.25, socket_timeout=0.25, retry=Retry(NoBackoff(), 0),
)

T = TypeVar("T")


@dataclass(frozen=True)
class Settings:
    status: str
    traffic_split: float
    rules: str | None = None    # as JSON; None: everybody can take part

    @property
    def targeting(self) -> Targeting:
        return Targeting.from_json(self.rules)


def get(experiment_id: str) -> Settings | None:
    """None if there is no such experiment."""
    cached = _ask_redis(lambda r: r.get(_key(experiment_id)))
    if cached:                                  # the pause is an empty string
        return Settings(**json.loads(cached))
    with read_conn() as con:
        row = con.execute(
            "select status, traffic_split, targeting from raw.experiments "
            "where experiment_id = ?",
            [experiment_id],
        ).fetchone()
    if row is None:
        return None
    settings = Settings(*row)
    copy = json.dumps(asdict(settings))
    _ask_redis(lambda r: r.set(_key(experiment_id), copy, ex=_TTL_S, nx=True))
    return settings


def forget(experiment_id: str) -> None:
    """The experiment has changed: read it from the warehouse again."""
    _ask_redis(lambda r: r.set(_key(experiment_id), "", ex=_PAUSE_S))


def cache_is_up() -> bool:
    return _ask_redis(lambda r: r.ping()) is not None


def _key(experiment_id: str) -> str:
    return f"experimentiq:settings:{experiment_id}"


def _ask_redis(command: Callable[[redis.Redis], T]) -> T | None:
    try:
        return command(_redis)
    except redis.RedisError:
        return None
