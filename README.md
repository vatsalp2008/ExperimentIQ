# ExperimentIQ

[![CI](https://github.com/vatsalp2008/ExperimentIQ/actions/workflows/ci.yml/badge.svg)](https://github.com/vatsalp2008/ExperimentIQ/actions/workflows/ci.yml)

**End-to-end A/B testing & causal-inference platform with a SQL-native analytics
backbone.** ExperimentIQ takes an experiment from its events, simulated or your own,
through a dbt transformation layer to a statistically rigorous readout —
CUPED variance reduction, sequential testing, SRM hard-blocks, delta-method ratio
metrics, novelty detection, and causal inference (DiD + PSM).

> **Status:** works end to end — simulator or file → DuckDB (directly, or streamed through
> Kafka) → dbt → statistics → API and six-panel dashboard. All of that needs nothing but
> DuckDB. Optional services in Docker add streaming (Kafka), an assignment service
> (Postgres, Redis) and a history of readouts (MLflow). DuckDB is the only
> warehouse; there is no Snowflake deployment. Deliberate differences from the original
> spec are listed in [ADR-008](docs/ADR-008-phase1-deviations.md).

---

## Architecture

```
[Event Simulator] ──── generate-data ───────► [DuckDB raw layer]
  100k-scale users, funnel, treatment lift,   ▲    raw.events / assignments /
  novelty decay, seasonality, bots, late      │     experiments / user_covariates
  arrivals                                    │           │
                                              │           │
[Your own events] ──── import-data ───────────┤           │
  CSV, Parquet or JSON                        │           │
                                              │           │
[Kafka] ── kafka-consume ─────────────────────┘           │
  ▲   events of an app or the simulator                   │
  │                                                       │
[Assignment service]                                      │
  log in Postgres, settings cached in Redis               ▼
                                              [dbt transformation layer]
                                              staging → intermediate → marts
                                              (15 models, 25 data tests)
                                                          │
                                                          ▼
                                              [Statistical engine]  ◄── CLI / analysis.py
                                              power · welch · delta-method · quantiles · CUPED ·
                                              sequential (OBF/Pocock/mSPRT) ·
                                              multiple-testing · SRM · novelty ·
                                              causal (DiD, PSM)
```

Simulated and imported events go straight into DuckDB, which needs no other service. Live
ones come [through Kafka](#kafka-streaming). The simulator assigns its own users; the
[assignment service](#assignment-service) does it for an app. Everything ends up in the same
raw tables.

---

## Statistical methods

| Method | Module | One-liner |
|---|---|---|
| Power / sample size | `stats_engine/power.py` | Required N for a target MDE + runtime power check |
| Welch's t-test | `stats_engine/hypothesis.py` | Difference in means, unequal variance ([ADR-001](docs/ADR-001-welch-ttest.md)) |
| Mann-Whitney U | `stats_engine/hypothesis.py` | Non-parametric test for skewed metrics |
| Delta method | `stats_engine/hypothesis.py` | Correct SEs for ratio metrics ([ADR-003](docs/ADR-003-delta-method.md)) |
| Quantile test | `stats_engine/hypothesis.py` | Percentiles such as the p95 of all page loads ([ADR-016](docs/ADR-016-load-times.md)) |
| CUPED | `stats_engine/cuped.py` | Pre-experiment covariate variance reduction ([ADR-002](docs/ADR-002-cuped.md)) |
| Sequential testing | `stats_engine/sequential.py` | O'Brien-Fleming / Pocock boundaries + mSPRT ([ADR-004](docs/ADR-004-sequential-testing.md)) |
| Multiple testing | `stats_engine/multiple_testing.py` | Bonferroni / Holm / Benjamini-Hochberg |
| Bayesian A/B | `stats_engine/bayesian.py` | Beta-Binomial: P(treatment>control), credible interval, expected loss ([ADR-009](docs/ADR-009-bayesian.md)) |
| SRM detection | `stats_engine/srm.py` | Chi-square hard block on split mismatch ([ADR-007](docs/ADR-007-srm-hard-block.md)) |
| Novelty detection | `stats_engine/novelty.py` | Weekly effect decay, tested for significance |
| Metric catalog | `stats_engine/metrics.py` | The nine metrics an experiment can use: which way is better, and the test and correction each one gets |
| Ship decision | `stats_engine/decision.py` | One verdict with a reason for every check ([ADR-013](docs/ADR-013-ship-decision.md)) |
| Causal: DiD | `stats_engine/causal/did.py` | Difference-in-Differences with errors clustered by unit, overall and per period; parallel-trends check |
| Causal: PSM | `stats_engine/causal/psm.py` | Propensity-score matching, ATT + balance; compared with DoWhy and EconML ([ADR-008](docs/ADR-008-phase1-deviations.md)) |
| Causal: Synthetic Control | `stats_engine/causal/synthetic_control.py` | Donor-weighted control for one treated unit ([ADR-010](docs/ADR-010-synthetic-control.md)) |
| Interference | `stats_engine/interference.py` | Cluster randomization + design effect + spillover detection ([ADR-011](docs/ADR-011-interference.md)) |

Every method with a trusted reference is validated against it: scipy and statsmodels in
`tests/`, DoWhy and EconML in `causal_check/`. Tests build their own temporary warehouse, so
they never touch yours. CI runs the whole suite on every push, including the dbt build, with
live Kafka, Postgres, Redis and MLflow.

---

## Demo results

Numbers below are from the default run (20,000 users, 21 days, ~228k events;
reproduce with `make demo`). They are the *measured* values, not aspirations.

**Treatment effect (checkout CTA redesign):** the primary metric is purchase
rate; click-through rate, revenue, error rate and load time are guardrails.

| Metric | Role | Δ (treatment − control) | 95% CI | p-value | Significant |
|---|---|---|---|---|---|
| purchase_rate (delta) | primary | +0.0041 | [0.0012, 0.0071] | 0.006 | ✅ |
| ctr (delta) | guardrail | +0.0080 | [0.0055, 0.0104] | 1.3e-10 | ✅ |
| revenue (CUPED) | guardrail | +2.03 | [0.69, 3.36] | 0.003 | ✅ |
| revenue (Welch, for comparison) | | +2.04 | [0.55, 3.54] | 0.007 | ✅ |
| error_rate (delta) | guardrail | +0.0005 | [−0.0007, 0.0016] | 0.410 | |
| load_time_p95 (quantile) | guardrail | +17 ms | [−36, 69] | 0.534 | |
| conversion_rate (CUPED) | secondary | +0.0124 | [0.0027, 0.0221] | 0.012 | ✅ |
| pageviews_per_session (delta) | secondary | +0.0111 | [−0.0067, 0.0288] | 0.221 | |
| session_duration (delta) | secondary | +7.7 s | [4.3, 11.1] | 1.0e-5 | ✅ |
| load_time_p50 (quantile) | secondary | +1 ms | [−14, 16] | 0.907 | |

P-values are shown before correction. After correcting within each role
(Bonferroni for guardrails, Benjamini-Hochberg for secondary metrics) every ✅
still holds. The change was never meant to touch errors or load times, and it doesn't.
Visits get longer because more of them go on to the checkout.

- **CUPED:** covariate correlation ρ≈0.45 → **~20% variance reduction** on
  revenue; the 95% CI tightens from width 2.99 → 2.68 (equivalent to running the
  experiment ~1.25× longer, for free).
- **SRM:** observed split 0.501 (p=0.77) → passes; arms comparable.
- **Sequential testing:** checking daily for p < 0.05 would have stopped the
  experiment on day 6. Of the five planned looks (O'Brien-Fleming), the one on day 17
  is the first that allows stopping. The always-valid p-value, which may be checked on
  any day, never drops below 0.05 (0.17 at the end).
- **Novelty:** **possible** — the first-week effect is ~1.8× the later effect, but
  at this size that could be noise (p=0.18), so it is shown and does not block.
- **Decision:** **keep running** — the gain is significant and no guardrail
  got worse, but 20,000 users give only 76% power to detect a 10% change in purchase
  rate. The target is 80%, which takes about 1,000 more users per group.

The verdict is one of *ship*, *keep running*, *do not ship* or *invalid*. It is
decided by the experiment's own primary metric and guardrails, and always lists the
checks behind it ([ADR-013](docs/ADR-013-ship-decision.md)).

**SQL optimization** (`make sql-benchmark`): "revenue per user, per variant",
answered from raw events and from the `experiment_metrics` mart. The benchmark
checks that both queries return the same rows before it reports a speedup.

| Raw events | From raw events | From the mart | Speedup |
|---|---|---|---|
| 228k (default demo) | 28 ms | 0.6 ms | **45×** |
| 2.28M (200,000 users) | 132 ms | 1.1 ms | **115×** |
| 11.4M (ten experiments, one is asked for) | 477 ms | 1.9 ms | **250×** |

Best of repeated runs on a 12-core laptop. The dashboard's SQL Explorer measures the
same on your own data, and its query plan shows where the raw query spends its time.

**Ten million events** (`make scale-benchmark`): ten experiments with 88,000 users each.
When the next day's 444,000 events have arrived, a build takes 5.8 seconds instead of the
9.5 from scratch. dbt adds only the new events and calculates only the days they belong to.
About 3 seconds of both is dbt starting up. If more than that has changed, such as a
model's SQL or deleted data, it notices and starts over
([ADR-019](docs/ADR-019-incremental-builds.md)).

---

## Your own experiments

Create one in the dashboard's **Builder** or with `POST /experiments`. You choose the
primary metric, the guardrails, the traffic split and the smallest change worth
finding. It can be limited to some users: countries, devices, or accounts up to a certain
age ("new users only" is 0 days). A new experiment has no data, so the next step is to
import or simulate some.

### Real events

The Builder's **Import data** card takes a file with events from your own app or shop. So
does the command line:

```bash
python cli.py import-data exp_checkout_v2 events.csv --dry-run      # only look
python cli.py import-data exp_checkout_v2 events.csv \
    --column visitor=user_id --event checkout_done=purchase --group blue=control
```

The file can be CSV, Parquet or JSON, with one row per event: a user, the event's name and
the time. Everybody's group can be another column, a second file, or come from the
[assignment service](#assignment-service). Revenue, sessions, devices, load times and so on
are used if they are there. Common names are recognized, and you say what the others mean.

Nothing is written before the file has been checked. You see what was recognized, which
rows have problems, how many users each group has and which metrics will be missing. Then
it is everything or nothing, and importing a file twice adds nothing. If the events go back
to the 14 days before the experiment, CUPED uses what each user spent then
([ADR-018](docs/ADR-018-import.md)).

Two checks with larger files:

- **The demo, exported under other names and imported again:** the same result for all nine
  metrics, for the traffic split and for every single day.
- **[Search logs published by Wikimedia](https://github.com/wikimedia-research/Discovery-Hiring-Analyst-2016)**
  (400,165 rows): group a clicks on 36.1% of its result pages and group b on 15.5%, as a
  separate query on the file confirms. The verdict is still *invalid*. The groups have
  29,427 and 38,586 users, which is not what a 50/50 split looks like. The description
  doesn't say which split was intended.

1.2 million events take about 9 seconds, including the dbt models.

### Simulated events

In the Builder or from the command line:

```bash
python cli.py generate-data exp_checkout_v2 --scenario fading
```

A scenario decides what the change does to users, so the right verdict is known in
advance:

| Scenario | What happens to treated users | Right verdict |
|---|---|---|
| `winner` | Every metric improves and stays improved | ship |
| `no_effect` | Nothing changes | do not ship |
| `harmful` | Every metric gets worse | do not ship |
| `fading` | A strong first week that wears off, leaving a small gain | keep running |
| `guardrail_breach` | The primary metric improves while a guardrail gets worse | do not ship |

The default of 50,000 users over 21 days is enough to detect a 10% change in any
metric at a 50/50 split. To check that, every scenario was simulated four times with each
of the nine metrics as the primary one: **178 of 180 verdicts were right.** One winner was
told to keep running by a false novelty alarm, and one change without any effect looked
like a win. Tests at the 5% level make such mistakes now and then, by design.

Every experiment gets its own users, so generating data never changes the results of
another one. `make seed` and `make demo` start over with a new warehouse that holds
only the demo.

---

## API

`make api` starts the FastAPI backend at `http://localhost:8000` (interactive
docs at `/docs`). Backed by the same DuckDB warehouse — no extra services.

| Method | Route | Purpose |
|---|---|---|
| GET | `/experiments` · `/experiments/{id}` | List / fetch experiment config |
| POST | `/experiments` | Create an experiment (status `draft`) |
| POST | `/experiments/{id}/{start\|stop\|archive}` | Lifecycle transition |
| POST | `/experiments/{id}/import` | Check a file with real events. With `dry_run=false`: import it, then rebuild the dbt models |
| POST | `/experiments/{id}/data` | Simulate users and events, then rebuild the dbt models |
| GET | `/results/{id}` | Full statistical readout: every metric with its role, SRM, power, novelty, verdict |
| GET | `/results/{id}/sequential` | The primary metric after every day, against the planned interim looks |
| GET | `/meta/metrics` · `/meta/scenarios` · `/meta/power` | Metrics an experiment can use · what can be simulated · sample-size calculator |
| GET | `/health` · `/health/srm/{id}` · `/health/late/{id}` | Service liveness · SRM pre-check · late-arriving events |
| GET | `/causal/{id}` · `/interference` | The causal methods · the interference demos |
| POST | `/query` · `/query/explain` | One read-only SQL statement · its query plan, with rows and time per step |
| GET | `/benchmark/{id}` | One question asked of the raw events and of the mart, timed |
| GET | `/registry/experiments` · `/…/{id}/versions` | Versioned definitions + history |
| POST | `/registry/experiments/{id}/versions` | Publish a new config version |
| GET | `/assign/{id}/{user}` · `/users/{user}/assignments` | The variant a user has, or whether they could take part and what they would get. It only looks; the [assignment service](#assignment-service) assigns |
| WS | `/ws/updates` | Says when the results were calculated: right away, and again after every build |
| WS | `/ws/experiments/{id}/live` | Replays the primary metric's effect and its interval, day by day |

The `/results` endpoint reuses `analysis.py` — the same orchestration the CLI
uses — so the API and CLI can never disagree.

The API has no login and is meant for your own computer. It answers programs and pages from
`localhost`, and refuses requests that come from other websites.

## Dashboard

A **React 19 + TypeScript** dashboard (Vite + Tailwind + Zustand + Recharts) with
six panels, talking to the FastAPI backend. Chart colors use a CVD-validated
palette (control = blue, treatment = orange; status colors ship with icon+label).

```bash
make api               # terminal A: backend on :8000
make dashboard-install # once
make dashboard         # terminal B: Vite dev server (opens on :5173+)
make dashboard-test    # operates it in a real browser, with an API and data of its own
```

Panels: **Builder** (create experiments with their metrics, guardrails and targeting
rules, import or generate their data, lifecycle actions, power calculator, user lookup),
**Live Results** (the verdict with its checks, every metric by role on one shared
scale, results with and without CUPED, when the experiment could have been stopped, a
power meter, a frequentist-vs-Bayesian comparison, a replay day by day), **Diagnostics** (SRM,
novelty-decay curve, assignment balance over time, late-arriving events), **Causal** (DiD with both groups
before and after a launch and a parallel-trends chart, PSM with a covariate-balance
chart, and Synthetic Control with a treated-vs-synthetic trajectory), **Interference** (cluster-randomization design effect + spillover
scatter), and **SQL Explorer** (read-only queries against DuckDB with ready-made ones to
start from, the query plan, and raw events timed against the mart).

An open page shows new results by itself, whoever had them calculated: the page, the command
line, or the loader for [live events](#kafka-streaming).

## Assignment service

Decides which group of an experiment a user is in, and remembers it.

```bash
make up                # start the services, among them Postgres and Redis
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
([ADR-017](docs/ADR-017-targeting-rules.md)).

Redis keeps each experiment's status, split and rules, and is cleared when they change. It
is optional, but without it an answer takes 9 ms instead of 1 ms, and while dbt rebuilds
the models it takes until dbt is done. [ADR-014](docs/ADR-014-assignment-service.md) has
the reasons and the limits.

Postgres and Redis use the ports 5433 and 6380, so they don't get in the way of your
own. `make down` removes the containers and keeps the assignments.

## Readout history (MLflow)

Results are computed from the current data whenever somebody asks, so the verdict of
last week is gone once new data has arrived. With MLflow running, a readout is kept when
the command line prints one, when data was generated, and when an experiment is stopped.

```bash
make up                # start the services, among them MLflow
make run-experiment    # ends with a link to the recorded run
```

To see them all, open **http://localhost:5001** and choose *Model training* at the top
left. MLflow starts with its pages for language models and remembers the choice. Every
experiment has a list of runs, each named after its verdict. A run holds the reason and
the checks behind the verdict, the experiment's settings, the numbers worth comparing,
and the full readout as JSON.

Without MLflow nothing is recorded and everything else works the same
([ADR-015](docs/ADR-015-mlflow.md)).

## Kafka streaming

Events and assignments can also arrive as a stream. Then the results keep up with it, and so
does every open dashboard.

```bash
make up                # start the services, among them Kafka (a single broker, without ZooKeeper)
make kafka-consume     # every 10 seconds: load what has arrived and rebuild the models
```

The [assignment service](#assignment-service) sends every new assignment by itself. An app
sends its events to the topic `raw-events`, as JSON. The first four fields are needed. The
others are called like the columns of `raw.events` in [schema.sql](warehouse/schema.sql).

```json
{"event_id": "5f0c2a", "user_id": "alice", "event_type": "purchase", "ts": "2026-06-10T10:00:00Z", "revenue": 25}
```

Without an app, the simulator can do that for an experiment you have created:

```bash
python cli.py kafka-produce exp_checkout_v2 --rate 10000      # messages per second
```

**No event gets lost.** A message counts as read only once the warehouse has stored it, and
what arrives twice counts once. In a trial with 6,000 users, the loader was killed twice, the
assignment service once, and Kafka was restarted. The results were still exactly what the app
had counted. While Kafka is away, the service keeps assigning and sends everything later. Kafka
itself keeps messages for a week, so the loader has to run at least that often.

**It is fast enough for the 10,000 to 100,000 events per second of the spec.** On a 12-core
laptop, 620,000 messages per second can be sent and 200,000 stored. With 10,000 per second
and a build every 5 seconds, loading and building took about 3 of them
([ADR-020](docs/ADR-020-kafka.md)).

## Quick start

Requires **Python 3.12** ([why](docs/ADR-008-phase1-deviations.md)). Docker is only
needed for the optional services.

```bash
make install          # venv + dependencies
make demo             # seed → dbt build → statistical readout
make api              # start the FastAPI backend (/docs for Swagger UI)
```

Everybody gets the same package versions: `requirements.txt` and
`dashboard/package-lock.json` list them exactly. `make update-packages` moves the Python
ones to the newest that `requirements.in` allows.

Or step by step:

```bash
make seed             # simulate the demo into a new DuckDB warehouse
make dbt-build        # run all dbt models + data tests (after an update, this also upgrades your warehouse)
make run-experiment   # full statistical readout
make sql-benchmark    # naive vs. mart query timing
make scale-benchmark  # the same with ten million events (2 minutes, 2 GB, deleted afterwards)
make causal-demo      # DiD + PSM
make test             # the full test suite
make causal-check     # the matching against DoWhy and EconML, in an environment of their own
make dashboard-test   # the dashboard in a real browser
make dbt-docs         # lineage graph
```

---

## Project structure

```
experimentiq/
├── simulator/            # user profiles, funnel simulator, scenarios
├── docker-compose.yml    # the optional services: Kafka, Postgres, Redis, MLflow
├── assignment_service/   # who is in which group: targeting rules, hashing, log in Postgres, cache in Redis
├── warehouse/
│   ├── schema.sql        # DuckDB raw-layer DDL
│   └── dbt_project/      # staging / intermediate / marts + tests + macros
├── stats_engine/         # the statistical core (+ causal/)
├── api/                  # FastAPI backend: routers/, ws/, schemas
├── dashboard/            # React 19 + TS dashboard (Vite, Tailwind, Zustand, Recharts)
├── tests/                # oracle-checked pytest suite (stats, API, services)
├── causal_check/         # the matching against DoWhy and EconML
├── .github/workflows/    # CI: tests with all services, dashboard lint, build and browser tests
├── analysis.py           # orchestration (shared by CLI and API)
├── cli.py                # Typer CLI
├── benchmark.py          # raw-events vs. mart timing (shared by CLI and API)
├── query_plan.py         # what DuckDB did to answer a query, for any DuckDB version
├── registry.py           # experiment version history
├── tracking.py           # keeps readouts as runs in MLflow
├── event_import.py       # real events for experiments you create
├── table_files.py        # reads CSV, Parquet and JSON files
├── experiment_data.py    # simulated data for experiments you create
├── kafka_io.py           # the topics in Kafka, and sending to them
├── kafka_load.py         # from Kafka into the warehouse, and results that stay up to date
├── db.py                 # every DuckDB connection: many readers or one writer
├── dbt_build.py          # runs dbt, and decides whether adding new data is enough
├── scale_benchmark.py    # builds and queries with ten million events
├── docs/                 # architecture decision records (ADRs)
├── Makefile
├── requirements.in       # what the project needs
└── requirements.txt      # the exact version of every package, made from it
```

---

## Architecture decision records

1. [Welch's t-test over Student's](docs/ADR-001-welch-ttest.md)
2. [CUPED over collecting more data](docs/ADR-002-cuped.md)
3. [Delta method for ratio metrics](docs/ADR-003-delta-method.md)
4. [Sequential over fixed-horizon testing](docs/ADR-004-sequential-testing.md)
5. [dbt over raw SQL scripts](docs/ADR-005-dbt.md)
6. [DuckDB for local development](docs/ADR-006-duckdb.md)
7. [SRM as a hard block](docs/ADR-007-srm-hard-block.md)
8. [Phase-1 deviations from the spec](docs/ADR-008-phase1-deviations.md)
9. [Bayesian A/B testing alongside frequentist](docs/ADR-009-bayesian.md)
10. [Synthetic Control alongside DiD](docs/ADR-010-synthetic-control.md)
11. [Interference: cluster randomization + spillover](docs/ADR-011-interference.md)
12. [Experiment registry: versioning + stateless assignment](docs/ADR-012-experiment-registry.md)
13. [One ship decision, with reasons](docs/ADR-013-ship-decision.md)
14. [The first assignment is written down and stays](docs/ADR-014-assignment-service.md)
15. [MLflow keeps the readouts that matter](docs/ADR-015-mlflow.md)
16. [Load times and errors: percentiles, and lower is better](docs/ADR-016-load-times.md)
17. [Targeting rules decide who takes part, before anybody gets a group](docs/ADR-017-targeting-rules.md)
18. [Imported events are checked first, then it is all or nothing](docs/ADR-018-import.md)
19. [A build adds what is new, and starts over when that is not enough](docs/ADR-019-incremental-builds.md)
20. [A message counts as read only once it is stored](docs/ADR-020-kafka.md)

---

## References

- Deng, Xu, Kohavi, Walker (2013). *Improving the Sensitivity of Online
  Controlled Experiments by Utilizing Pre-Experiment Data* (CUPED).
- Deng, Knoblich, Lu (2018). *Applying the Delta Method in Metric Analytics: A
  Practical Guide with Novel Ideas* (ratios and percentiles).
- Johari, Pekelis, Walsh (2015). *Always Valid Inference: Bringing Sequential
  Analysis to A/B Testing* (mSPRT).
- O'Brien & Fleming (1979). *A Multiple Testing Procedure for Clinical Trials.*
- Benjamini & Hochberg (1995). *Controlling the False Discovery Rate.*
- Stucchio (2015). *Bayesian A/B Testing at VWO* (expected-loss decision rule).
- Abadie, Diamond, Hainmueller (2010). *Synthetic Control Methods for Comparative
  Case Studies.*
- Abadie, Imbens (2006). *Large Sample Properties of Matching Estimators for Average
  Treatment Effects* (the standard error of the matching).

---

*Built by Vatsal Patel · github.com/vatsalp2008/ExperimentIQ*
