# ADR-012: Experiment registry — versioned definitions + stateless assignment API

**Status:** Accepted. The registry still works this way. The assignment part was
replaced by [ADR-014](ADR-014-assignment-service.md): a changed traffic split moves users
to the other group unless their first assignment is stored.

## Context
Downstream teams need to answer two operational questions without reading the
warehouse directly: "which experiments are running (and how has this one's
definition changed)?" and "what variant is user X in for experiment Y?".

## Decision
Expose an **experiment registry** over the API:
- an append-only `raw.experiment_versions` table (config governance) with a
  `config_hash` per version;
- registry endpoints to list current definitions (with a status filter), read
  version history, and publish a new version;
- a **stateless assignment lookup** (`/assign/{experiment_id}/{user_id}` and
  `/users/{user_id}/assignments`) that *computes* the variant on demand.

## Rationale
- **Versioning as append-only history.** `raw.experiments` stays the "current"
  pointer; every published change appends an immutable version. A `config_hash`
  makes no-op publishes a 409, so history reflects real changes only.
- **Assignment is computed, not stored.** The consistent-hashing assignment logic
  (`assignment_service/hasher.py`, built and unit-tested in Phase 1) means the
  same `(experiment_id, user_id)` always maps to the same bucket, so "who is
  assigned" needs no assignment table — any node returns the same answer. The
  registry finally exposes that logic over HTTP, closing the loop on the
  assignment service.
- **Read-only where it can be.** Lookups use read-only DuckDB connections;
  publishing takes a short write connection.

## Consequences
- The registry is intentionally lightweight: no auth/RBAC, no per-experiment
  targeting-rule storage (eligibility is evaluated trivially-true here since the
  demo experiment has no stored rules). Those are natural follow-ups.
- Publishing mutates the persistent DuckDB, so tests are written to be
  state-robust rather than assuming a pristine version history.
