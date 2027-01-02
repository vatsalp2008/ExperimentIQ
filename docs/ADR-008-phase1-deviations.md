# ADR-008: Phase-1 deviations from the original spec

**Status:** Accepted

## Context
The full spec is an 8–10 week platform. Phase 1 builds a tested vertical
foundation (warehouse + dbt + simulator + stats engine + CLI). A few deliberate
deviations were made for correctness and to fit the runtime environment.

## Decisions

### 1. Python 3.12, not 3.14
The machine has Python 3.14, but dbt 1.11 does not start on it (a mashumaro
serialization incompatibility). Python 3.12 is the stable sweet spot for the whole dbt +
scientific stack.

dbt stays on the 1.11 line. Version 1.10 needs an `sqlparse` with known vulnerabilities,
and version 1.12 comes with an experimental parser that has to be downloaded and built
during the installation. Every package is installed in one exact version, listed in
`requirements.txt`.

### 2. DiD/PSM implemented directly; DoWhy and EconML check the matching
DiD is an OLS regression (statsmodels) and PSM is nearest-neighbour matching on a
logistic propensity score (scikit-learn). A thin, readable implementation is more
transparent than a black-box call.

The two libraries can't be installed next to the rest: DoWhy needs SciPy 1.15 or older, and
this project a newer one. So they have an environment of their own (`causal_check/`), where
CI compares them with the matching on simulated data with a known effect:

- **DoWhy** gets exactly the same effect from the same scores, and nearly the same from its own.
- **EconML** gets there in another way (doubly robust) and agrees within the margin of error.

The comparison also found a mistake. The standard error took all pairs as independent, but a
control can be in many of them. So a 95% interval held the true effect only 75% of the time,
and with strong selection 50%. Now the error is calculated as Abadie and Imbens (2006) do it,
and the intervals hold what they promise: 93% to 95%. DoWhy's bootstrap confirms it.

### 3. Pluggable event sink; Kafka deferred
The simulator writes through an `EventSink` interface whose default
(`DuckDBSink`) loads straight into DuckDB — zero infrastructure. A Kafka sink
drops in behind the same interface in a later phase without touching the
simulator. This keeps the "Kafka pipeline" story available without blocking the
analytical core.

Kafka is there by now, and not only for the simulator ([ADR-020](ADR-020-kafka.md)).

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
