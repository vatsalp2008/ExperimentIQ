# ADR-016: Load times and errors: percentiles, and lower is better

**Status:** Accepted

## Context
Two of the most common guardrails were missing: how fast pages load, and how often they
fail. Neither fitted the catalog.
- **Lower is better.** The verdict, the novelty check and every text took "higher" to
  mean "good".
- **An average hides what matters.** Complaints come from the slowest pages, so load
  times are judged by a percentile such as the p95. The catalog had only means and
  ratios.
- **One user's page loads resemble each other.** They come from the same phone on the
  same connection. A test that counts each one as independent evidence is far too sure
  of itself.

## Decision
- **Each metric carries its direction** (`lower_is_better`). Nothing else looks at the
  sign of a difference to decide whether it is good: the verdict, its texts, the novelty
  check, the scenarios and the dashboard all ask the metric.
- **Percentiles get their own test,** `stats_engine/hypothesis.py::quantile_test`, after
  Deng, Knoblich & Lu (2018), section 4.2. The share of page loads below a given time is
  a ratio metric, so the delta method (ADR-003) gives its standard error and allows for
  one user's page loads resembling each other. That error is then translated from a
  share into milliseconds. Only users with a page load count.
- **The marts keep every load time,** as one list per user and day. Percentiles of days
  can't be added up to the percentile of a month.
- **A metric without data is left out and named.** If it is a guardrail, the verdict is
  `keep_running`: nobody knows whether it held (ADR-013).

## Rationale
Measured on simulated experiments without an effect, with 200 to 5,000 users per group:

| | Median | p95 |
|---|---|---|
| False alarms (5% is right) | 5.1% to 5.8% | 4.1% to 5.2% |
| The same, counting every page load as independent | 40% to 43% | 32% to 34% |
| Standard error with 3,000 users | 12.8 ms | 55.3 ms |
| The same from a bootstrap over users | 12.4 ms | 57.2 ms |

- **The 95% intervals contain the truth** in 94.7% to 96.1% of the experiments.
- **Why not a bootstrap?** It is just as good, but repeats the calculation hundreds of
  times. The day-by-day readout already runs the test once for every day. For 50,000
  users all 21 days take about two seconds this way.
- **Why not each user's average?** It would need no new test. But it answers another
  question, and a page that is slow once in twenty times hardly moves it.

## Consequences
- **Error rate and load time belong together.** A page that fails has no load time. If
  slow pages start to fail, load times alone look better than before.
- **Percentiles need enough users.** With too few, the p95 would be a guess, and the
  metric is reported as having no data.
- **Older events have no load times.** Every build first adds the missing columns to an
  older warehouse, so its other results stay as they were.
- **The demo's other numbers did not move.** The simulator draws everything about pages
  from random numbers of its own.
