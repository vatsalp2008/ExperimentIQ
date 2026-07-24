# ADR-005: dbt for the transformation layer over raw SQL scripts

**Status:** Accepted

## Context
Raw events and assignments must be transformed into experiment-ready metric
tables. This can be done with ad-hoc SQL scripts or a transformation framework.

## Decision
Use **dbt Core** (`warehouse/dbt_project/`) with a three-tier model layout:
staging → intermediate → marts.

## Rationale
- **Modularity & lineage:** `ref()` builds a DAG; `dbt docs` renders the lineage
  graph automatically. Ad-hoc scripts have no dependency graph.
- **Testing:** data-quality tests live next to the models (built-in
  `unique`/`not_null`/`accepted_values` plus singular tests such as
  no-double-assignment and events-after-assignment).
- **Reproducibility:** `dbt build` runs models and tests together; the same
  models run on DuckDB now and Snowflake later with no SQL changes.
- Raw scripts do not scale past a couple of contributors.

## Consequences
A dbt dependency and a `profiles.yml`. Dialect differences from the spec's
BigQuery/Postgres SQL are handled with a small `safe_divide` macro and
DuckDB-native functions.
