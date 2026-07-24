# ADR-008: Phase-1 deviations from the original spec

**Status:** Accepted

## Context
The full spec is an 8–10 week platform. Phase 1 builds a tested vertical
foundation (warehouse + dbt + simulator + stats engine + CLI). A few deliberate
deviations were made for correctness and to fit the runtime environment.

## Decisions

### 1. Python 3.12, not 3.14
The machine has Python 3.14, but dbt 1.10 breaks on it (a mashumaro
serialization incompatibility) and the newest dbt-core pulls an experimental
parser that builds via a flaky network download. Python 3.12 is the stable sweet
spot for the whole dbt + scientific stack. dbt is pinned to `dbt-core==1.10.22` /
`dbt-duckdb==1.10.1`.

### 2. DiD/PSM implemented directly, no DoWhy/EconML
DiD is an OLS regression (statsmodels) and PSM is nearest-neighbour matching on a
logistic propensity score (scikit-learn). A thin, readable implementation is more
transparent and interview-legible than a black-box call, avoids a heavy
dependency, and — practically — DoWhy/EconML have no Python 3.14 wheels and are
awkward on 3.12.

### 3. Pluggable event sink; Kafka deferred
The simulator writes through an `EventSink` interface whose default
(`DuckDBSink`) loads straight into DuckDB — zero infrastructure. A Kafka sink
drops in behind the same interface in a later phase without touching the
simulator. This keeps the "Kafka pipeline" story available without blocking the
analytical core.

### 4. tz-naive UTC timestamps
`TIMESTAMPTZ` cast to a date depends on the session timezone, which made daily
metric bucketing non-deterministic (a spurious extra "week" appeared under a
non-UTC session). Storing tz-naive UTC timestamps makes `cast(… as date)`
deterministic everywhere.

### 5. FastAPI / WebSocket / React deferred
Phase 1 is headless (CLI). The `analysis.py` orchestration layer is written so
the future API can reuse it unchanged.

## Consequences
The analytical spine — the part that carries the interview/portfolio value — is
complete and tested. The deferred layers sit on top of a verified core.
