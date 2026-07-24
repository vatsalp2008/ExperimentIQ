# ADR-006: DuckDB for local development

**Status:** Accepted

## Context
The platform needs a SQL warehouse for the transformation and metrics layers.
Production relevance points to Snowflake; local development needs to be fast and
zero-cost.

## Decision
Use **DuckDB** as the local warehouse, with the dbt models written portably so
they can target **Snowflake** later (a stretch goal).

## Rationale
- Zero infrastructure: a single file, no server, no account, no cost — ideal for
  a solo, $0-budget build.
- Columnar and vectorized: fast analytical queries on millions of rows locally.
- SQL-compatible with the warehouse world; the same dbt models run on Snowflake.
- The simulator, dbt, and the CLI all share one DuckDB file as the single source
  of truth — no service layer needed in Phase 1.

## Consequences
Some SQL is DuckDB-flavoured (`date_diff`, `filter (where …)`, `list` types). A
`safe_divide` macro papers over the BigQuery `SAFE_DIVIDE` used in the spec.
Timestamps are stored tz-naive UTC to keep `cast(… as date)` deterministic across
session timezones (see ADR-008).
