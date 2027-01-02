# Optional services

The platform runs on DuckDB alone. These services add what a live product needs:

| Service | What it adds | Ports |
|---|---|---|
| [Assignment service](#assignment-service), with Postgres and Redis | Decides which group a user is in, and remembers it | 8001, 5433, 6380 |
| [Kafka](#kafka-streaming) | Events and assignments as a stream, and results that keep up with it | 9092 |
| [MLflow](#readout-history-mlflow) | Keeps past readouts | 5001 |

Everything except the assignment service itself runs in Docker:

```bash
make up                # start Kafka, Postgres, Redis and MLflow, and wait until they are ready
make down              # stop and remove them. Their data is kept, except for the cache
```

## Assignment service

Decides which group of an experiment a user is in, and remembers it.

```bash
make assignments       # http://localhost:8001/docs
make sync-assignments  # copy the assignments into the warehouse, if you don't use Kafka
```

An app asks before it shows the user anything:

```bash
curl -X POST localhost:8001/assignments -H 'content-type: application/json' \
     -d '{"experiment_id": "exp_001", "user_id": "alice"}'
# {"experiment_id":"exp_001","user_id":"alice","eligible":true,"variant":"control",
#  "assigned_at":"…","eligibility":{"all_users":true}}
```

The first request picks the group by hashing and writes it down in Postgres. Every
later one gets the same answer, also after the traffic split has changed. With the hash
alone, going from 50% to 30% would move a fifth of all users to the other group in the
middle of the experiment. The database allows one row per user and experiment: 200
simultaneous requests for the same new user got one answer and left one row.

Only a running experiment takes new users. After any error, show the control version:
the user was not written down, so they are not part of the experiment.

If the experiment has targeting rules, the app also sends what they ask for: `country`,
`device_type` or `account_age_days`. Somebody outside the rules gets `"eligible":false`
and no group, and is not written down. If an attribute is missing, the error names it.
Whoever has a group keeps it, also when they or the rules have changed since
([ADR-017](ADR-017-targeting-rules.md)).

Redis keeps each experiment's status, split and rules, and is cleared when they change. It
is optional, but without it an answer takes 9 ms instead of 1 ms, and while dbt rebuilds
the models it takes until dbt is done. [ADR-014](ADR-014-assignment-service.md) has
the reasons and the limits.

Postgres and Redis use the ports 5433 and 6380, so they don't get in the way of your own.

## Kafka streaming

Events and assignments can also arrive as a stream. Then the results keep up with it, and so
does every open dashboard.

```bash
make kafka-consume     # every 10 seconds: load what has arrived and rebuild the models
```

The [assignment service](#assignment-service) sends every new assignment by itself. An app
sends its events to the topic `raw-events`, as JSON. The first four fields are needed. The
others are called like the columns of `raw.events` in [schema.sql](../warehouse/schema.sql).

```json
{"event_id": "5f0c2a", "user_id": "alice", "event_type": "purchase",
 "ts": "2026-06-10T10:00:00Z", "revenue": 25}
```

Without an app, the simulator can do that for an experiment you have created:

```bash
.venv/bin/python cli.py kafka-produce exp_checkout_v2 --rate 10000      # messages per second
```

**No event gets lost.** A message counts as read only once the warehouse has stored it, and
what arrives twice counts once. In a trial with 6,000 users, the loader was killed twice, the
assignment service once, and Kafka was restarted. The results were still exactly what the app
had counted. While Kafka is away, the service keeps assigning and sends everything later. Kafka
itself keeps messages for a week, so the loader has to run at least that often.

**It is fast enough for 10,000 to 100,000 events per second,** which was the goal. On a 12-core
laptop, 620,000 messages per second can be sent and 200,000 stored. With 10,000 per second
and a build every 5 seconds, loading and building took about 3 of them
([ADR-020](ADR-020-kafka.md)).

## Readout history (MLflow)

Results are computed from the current data whenever somebody asks, so the verdict of
last week is gone once new data has arrived. With MLflow running, a readout is kept when
the command line prints one, when data was generated, and when an experiment is stopped.

```bash
make run-experiment    # ends with a link to the recorded run
```

To see them all, open **http://localhost:5001** and choose *Model training* at the top
left. MLflow starts with its pages for language models and remembers the choice. Every
experiment has a list of runs, each named after its verdict. A run holds the reason and
the checks behind the verdict, the experiment's settings, the numbers worth comparing,
and the full readout as JSON.

Without MLflow nothing is recorded and everything else works the same
([ADR-015](ADR-015-mlflow.md)).
