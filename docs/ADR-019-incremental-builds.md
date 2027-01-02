# ADR-019: A build adds what is new, and starts over when that is not enough

**Status:** Accepted

## Context
Every build calculated all models from all events. The longer the platform runs, the longer
that takes, although nearly all of it was calculated before. With live data there is a build
every few seconds.

dbt has incremental models for this. They are also a well-known source of wrong numbers. A
table that is only ever added to doesn't notice that old data was deleted, that the SQL of
a model has changed, or that an experiment now ends on another day.

## Decision
- **Two models are incremental.** `stg_events` adds the new events. `int_user_daily`
  calculates the days that got new events again, each as a whole. Everything after that is
  added up from the daily rows, as before.
- **New means: stored since the last build.** The warehouse notes when it stores a row
  (`loaded_at`). The time of the event would miss everything that arrives late.
- **Each build writes down what it was made from** (`raw.last_build`): a hash of the models'
  SQL, the newest row, how many rows there are, and when each experiment ends. The next one
  compares. If anything has changed besides new rows, `dbt_build.py` runs dbt with
  `--full-refresh`. That also happens after a failed build.
- **An event that is delivered twice counts as it was stored first.** What has been counted
  once stays as it is.

## Rationale
- **It pays off as the data grows.** Seconds per build on a 12-core laptop, with all data
  tests and the start of dbt, which takes about 3 of them:

  | | 10 million events | 30 million |
  |---|---|---|
  | After one more day of events | **5.8** | **9.9** |
  | From scratch | 9.5 | 28 |

  Before, every build took 7.7 seconds with 10 million events. `make scale-benchmark`
  repeats the first column. With the demo's 228,000 events it makes no difference: a build
  takes 3 seconds either way.
- **The cleaned events have to be stored for this.** As a view, `stg_events` removes the
  duplicates among all events each time it is read. That takes so long that making only
  the daily table incremental saved next to nothing.
- **Whole days, because a late event changes more than its own count.** It can make a visit
  longer or join two events to one visit.
- **When in doubt, start over.** That costs seconds. A number that is wrong costs more, and
  nobody would see it.

## Consequences
- **Adding gives the same models as starting over.** This was checked after 31 kinds of
  changes, among them late and repeated events, assignments that arrive after their events,
  deleted data, and a clock that was set back. The test suite repeats the important ones.
- **The warehouse needs twice the space, and a build from scratch takes longer,** because the
  cleaned events are stored as well: 1.3 instead of 0.7 GB with 10 million events.
- **A raw row that was edited by hand goes unnoticed.** Then run
  `.venv/bin/python cli.py dbt build --full-refresh`.
- **Running dbt directly skips the comparison.** `make dbt-build`, the API and the command
  line all go through `dbt_build.py`.
- **The marts are still built as a whole.** With 10 million events that takes 0.7 seconds.
