# ADR-007: SRM as a hard block

**Status:** Accepted

## Context
Sample Ratio Mismatch (SRM) is when the observed traffic split differs
significantly from the configured split (e.g. 52/48 when 50/50 was configured).

## Decision
Treat a failed SRM check as a **hard block**: if SRM is detected, the experiment
is flagged invalid and no ship decision is allowed
(`stats_engine/srm.py`, surfaced first in `cli.py::run-experiment`).

## Rationale
- SRM at experiment scale is almost never random noise — it signals a bug in
  assignment, logging, or the data pipeline (a crashing variant, a broken
  filter, a redirect that drops events).
- If assignment/logging is broken, the two arms are no longer comparable, so
  *every* downstream statistic is untrustworthy — however good the primary
  metric looks.
- The threshold is strict (α = 0.01): a false alarm is cheap (re-run the check),
  a missed pipeline bug is expensive (ship a wrong decision).
- Used as a mandatory pre-check at Microsoft, LinkedIn, Airbnb.

## Consequences
Correctness of the pipeline is a prerequisite to statistical validity, enforced
in code. Common SRM causes to debug: variant-specific crashes, asymmetric bot
filtering, assignment logged before eligibility, and late-arriving events for one
arm.
