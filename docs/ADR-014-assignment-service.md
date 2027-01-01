# ADR-014: The first assignment is written down and stays

**Status:** Accepted. Replaces the part of [ADR-012](ADR-012-experiment-registry.md)
that says an assignment never needs to be stored.

## Context
A user's group was computed and never stored: hash the user and the experiment, and
compare the result with the traffic split. That gives the same answer every time, but
only while the split stays the same. Lower it from 50% to 30%, and every user whose
hash lies between the two moves from treatment to control in the middle of the
experiment. That is a fifth of all users. They have now seen both versions, and a
lookup names the wrong group for what they did before.

The spec asks for an assignment service with a log in Postgres and a cache in Redis.

## Decision
`assignment_service/main.py` is a small HTTP service on port 8001.

- **The first answer counts.** `POST /assignments` picks the group with the same hash
  as before and writes it down in Postgres. Every later request gets that row,
  whatever the split is by then.
- **The database enforces it.** The primary key of the log is (experiment, user). If
  two requests for the same new user arrive together, one of them writes the row and
  the other one reads it.
- **Redis holds the experiment's status and split,** not the assignments.
- **`make sync-assignments` copies the log into `raw.assignments`,** where the dbt
  models pick it up.
- **All of it is optional.** The simulator, the analysis and the dashboard still need
  nothing but DuckDB.

## Rationale
- **Postgres, because many requests write at once.** DuckDB allows one writer, and
  nobody can read while it writes.
- **The hash still picks the group.** It spreads users evenly without any
  coordination, and in every experiment differently.
- **The cache goes where the time goes.** Finding a user in the log takes 0.5 ms, so a
  cache could hardly improve on it. Reading the experiment from DuckDB takes 8 ms. While
  dbt rebuilds the models it takes until dbt is done: 11.6 s in a test, against 0.6 s
  for the slowest request with Redis.

  | Measured over HTTP on a 12-core laptop | With Redis | Without |
  |---|---|---|
  | A user who is already assigned (median) | 1.0 ms | 9.0 ms |
  | A new user (median) | 1.3 ms | 9.7 ms |
  | Six clients at once | 3,500 per second | 600 per second |

- **A change counts at once.** Saving a new status or split clears the cached copy. For
  five seconds after that nothing is cached, because a request that read the old
  settings just before the change would otherwise put them back. A copy lives for 60
  seconds at most, in case something changes the warehouse without clearing it, as
  `make seed` does.
- **Copying compares both sides.** It adds the rows that the warehouse does not have, so
  it can be repeated, also after a crash. Remembering the time of the last copied row
  would be faster but could miss some: a row's time is set before the row is visible.

## Consequences
- **After any error, show the control version.** Without Postgres the service answers
  503 and assigns nobody, because a group that is not on record could change later. That
  user sees control and is not part of the experiment.
- **Changing the split of a running experiment is still a bad idea.** Nobody changes
  groups any more, but the SRM check compares all users with the current split. Those
  assigned under the old one make it fail ([ADR-007](ADR-007-srm-hard-block.md)). Start
  a new experiment instead.
- **The warehouse knows what was last copied.** The lookup in the API and the dashboard
  sees a new assignment only after `make sync-assignments`. The service itself knows it
  right away (`GET /assignments/{experiment_id}/{user_id}`).
- **The demo's users are not in the log.** The simulator assigns them directly in the
  warehouse, with the same hash.
- **Two parts of the spec are left out.** Assignments are not published to Kafka. They
  reach the warehouse by copying, and writing to two systems would need an outbox table
  so that neither can miss one. Targeting rules can be evaluated (`eligibility.py`), but
  experiments have nowhere to store them yet.
- There is no login. The service, Postgres and Redis listen on this computer only.
