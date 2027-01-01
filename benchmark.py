"""SQL benchmark: one question, answered from raw events and from the dbt mart.

The question is "how much revenue does each analysed user bring in, per variant?"
Both queries must return the same rows, otherwise the timing comparison means
nothing. The raw query therefore repeats the work the dbt models do once: drop
bots, deduplicate events, keep only events inside the user's experiment window,
and add up revenue per user.

Shared by the CLI and the API so they cannot drift apart.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

import duckdb

RAW_SQL = """\
with clean_events as (
    select *, row_number() over (partition by event_id order by received_at) as rn
    from raw.events
    where not is_bot
      and event_type in ('pageview', 'click', 'add_to_cart', 'purchase')
),
per_user as (
    select
        a.variant,
        e.user_id,
        coalesce(sum(case when e.event_type = 'purchase' then e.revenue end), 0) as revenue
    from clean_events e
    join raw.assignments a on e.user_id = a.user_id
    join raw.experiments x on a.experiment_id = x.experiment_id
    where e.rn = 1
      and a.experiment_id = $experiment_id
      and e.ts >= a.assigned_at
      and e.ts <= coalesce(x.end_date, 'infinity'::timestamp)
    group by a.variant, e.user_id
)
select variant, count(*) as n_users, avg(revenue) as mean_revenue
from per_user
group by variant
order by variant"""

MART_SQL = """\
select variant, count(*) as n_users, avg(revenue) as mean_revenue
from experiment_metrics
where experiment_id = $experiment_id
group by variant
order by variant"""


@dataclass
class BenchmarkResult:
    experiment_id: str
    n_events: int            # rows in raw.events the raw query has to read
    raw_ms: float            # best of N runs
    mart_ms: float
    speedup: float
    rows_match: bool         # False means the marts are stale: rebuild with dbt
    raw_sql: str             # both queries with the id filled in, ready to paste
    mart_sql: str


def _same_rows(a: list[tuple], b: list[tuple]) -> bool:
    return len(a) == len(b) and all(
        x[0] == y[0] and x[1] == y[1] and math.isclose(x[2], y[2], rel_tol=1e-9)
        for x, y in zip(a, b)
    )


def _filled_in(sql: str, experiment_id: str) -> str:
    return sql.replace("$experiment_id", "'" + experiment_id.replace("'", "''") + "'")


def run(con: duckdb.DuckDBPyConnection, experiment_id: str, runs: int = 5) -> BenchmarkResult:
    """Time both queries on ``con``. Raises ValueError if there is nothing to compare."""
    params = {"experiment_id": experiment_id}

    def best_ms(sql: str) -> tuple[float, list[tuple]]:
        best, rows = float("inf"), []
        for _ in range(runs):
            t0 = time.perf_counter()
            rows = con.execute(sql, params).fetchall()
            best = min(best, time.perf_counter() - t0)
        return best * 1000, rows

    mart_ms, mart_rows = best_ms(MART_SQL)
    if not mart_rows:
        raise ValueError(f"no metrics found for experiment '{experiment_id}'")
    raw_ms, raw_rows = best_ms(RAW_SQL)
    return BenchmarkResult(
        experiment_id=experiment_id,
        n_events=con.execute("select count(*) from raw.events").fetchone()[0],
        raw_ms=raw_ms,
        mart_ms=mart_ms,
        speedup=raw_ms / mart_ms,
        rows_match=_same_rows(raw_rows, mart_rows),
        raw_sql=_filled_in(RAW_SQL, experiment_id),
        mart_sql=_filled_in(MART_SQL, experiment_id),
    )
