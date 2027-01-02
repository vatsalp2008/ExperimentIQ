# ADR-020: A message counts as read only once it is stored

**Status:** Accepted

## Context
Kafka was in the project, but only the simulator used it. A consumer collected its events and
wrote them to the warehouse at the end. Every five seconds it told Kafka how far it had read,
so if it crashed before the end, those events were gone. The assignment service didn't send
anything to Kafka, and the "live" chart of the dashboard replayed days that were long over.

The spec asks for a real stream: 10,000 to 100,000 events per second, every assignment
published, and results that change while the data comes in.

## Decision
- **Store first, then mark as read.** `kafka-consume` writes a batch to the warehouse in one
  transaction, and only then tells Kafka how far it got. If it stops in between, the same
  messages come again. That does no harm: the models count an event once, and an assignment
  that the warehouse already has is left out.
- **The assignment log is also the list of what still has to be sent.** Every row says when
  Kafka got it. Once a second, a thread in the service sends the rows where that is missing.
- **`kafka-consume --follow` loads what is new every ten seconds and rebuilds the models.**
- **The dashboard follows the note that every build leaves**
  ([ADR-019](ADR-019-incremental-builds.md)). The API looks at the warehouse file once a
  second. After a build it tells every open page through `/ws/updates`, and the page loads the
  new results.
- **A message that can't be used is skipped and counted.** The loader says what is wrong and
  shows an example. If it stopped there, nothing behind that message would ever arrive.

## Rationale
- **Writing to Postgres and Kafka at once can't work.** Two systems don't change in one step.
  If the service stops between the two, or Kafka is away, one of them never hears of that
  assignment. The row in Postgres is written anyway, so it can also be the reminder.
- **Nobody waits for Kafka.** The service gives 2,100 new users per second a group with Kafka,
  and 2,150 without. If Kafka is away, the list grows until it is back.
- **Debezium would do the same by reading the log of Postgres itself.** That is another service
  to run, for one table that only ever grows.
- **The position is kept in Kafka, not in the warehouse.** Stored together with the data, it
  would make sure that nothing comes twice. But apps send events twice too, so the models have
  to deal with that anyway. And this way Kafka's own tools show how far the loader is.
- **The loader doesn't join a consumer group.** Only one program at a time can write to the
  warehouse, so there is nothing to share out. In a group, a loader that starts again after a
  crash would have to wait until Kafka gives up on the old one: 45 seconds by default.
- **The loader doesn't tell the dashboard itself,** because others start builds too: `make
  dbt-build`, the Builder and the import. They all leave the same note, and none of them has to
  know who is watching.
- **It is faster than the spec asks for.**

  | On a 12-core laptop | Messages per second |
  |---|---|
  | Sent with `--rate 100000` | 99,700 |
  | Sent without a limit | 620,000 |
  | Stored in the warehouse | 200,000 |

  In a run with 10,000 messages per second for a minute, and a build every 5 seconds, loading and
  building together took about 3 of them.

## Consequences
- **Nothing was lost when everything went wrong.** In a trial, an app asked for the groups of
  6,000 users and sent their events, some of them twice. Meanwhile the loader was killed twice,
  the service once, and Kafka was restarted. Afterwards the users, page views, clicks and
  revenue in the results were exactly what the app had counted.
- **Kafka keeps messages for a week.** If nobody loads them for longer than that, events are
  lost. Assignments are not, because `make sync-assignments` copies them from Postgres.
- **The API waits while a build is running.** With `--follow`, a request can take up to three
  seconds longer.
- **Like the other services, Kafka has no password** and listens on this computer only.
