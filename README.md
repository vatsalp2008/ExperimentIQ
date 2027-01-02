# ExperimentIQ

[![CI](https://github.com/vatsalp2008/ExperimentIQ/actions/workflows/ci.yml/badge.svg)](https://github.com/vatsalp2008/ExperimentIQ/actions/workflows/ci.yml)

**An A/B testing platform that turns raw events into a ship / don't-ship decision.** It cleans
the events, gives every metric the test that fits it, and ends with one verdict and the reasons
for it. All of that runs on a laptop.

![The Live Results panel. The verdict is "keep running", with the five checks behind it. Below is every metric with its change, its 95% interval and its p-value.](docs/images/live-results.png)

## What it does

- **It decides, and says why.** *Ship*, *keep running*, *do not ship* or *invalid*: the verdict
  follows from the primary metric and the guardrails that were chosen before the start, not from
  whichever metric looks best.
- **It uses the right test for each metric:** the delta method for ratios, CUPED for revenue, a
  quantile test for load times, and corrections for testing many metrics at once.
- **It can stop early without fooling itself.** Checking every day for p < 0.05 finds a false win
  in about 1 of 4 three-week experiments that have no effect. Sequential testing keeps that to 5%.
- **It notices when something is wrong,** such as a traffic split that doesn't match the plan, an
  effect that wears off, or events that arrive late.
- **It takes your own data,** from a file or live through Kafka. It can also simulate an
  experiment for which the right verdict is known.
- **It covers changes that can't be randomized** with difference-in-differences, propensity score
  matching and synthetic control.

## Quick start

You need Python 3.12 ([why not a newer one](docs/ADR-008-phase1-deviations.md#1-python-312-not-314))
and, for the dashboard, Node.js 22.

```bash
git clone https://github.com/vatsalp2008/ExperimentIQ.git
cd ExperimentIQ
make install              # the Python packages, in an environment of their own
make demo                 # simulates 20,000 users, builds the models, prints the verdict
make dashboard-install    # the dashboard's packages
```

Then start its two parts, each in a terminal of its own, and open **http://localhost:5173**:

```bash
make api                  # the backend on port 8000, with a description at /docs
make dashboard
```

From there, go on with [an experiment of your own](docs/own-experiments.md). `make up` starts the
[optional services](docs/services.md) in Docker, and `make help` lists every command.

## How it works

```mermaid
flowchart TB
    file["A file of yours<br/>CSV, Parquet, JSON"] --> duckdb
    subgraph live ["Live, with the optional services"]
        direction LR
        app[Your app] <-- which group? --> assign["Assignment service<br/>Postgres, Redis"]
        app -- events --> kafka[Kafka]
        assign -- assignments --> kafka
    end
    live --> duckdb
    simulator["Simulator<br/>with known effects"] --> duckdb
    subgraph duckdb ["DuckDB, with models built by dbt"]
        direction LR
        raw[(Raw events)] --> staging["Staging<br/>no bots, no duplicates"] --> intermediate["Intermediate<br/>per user and day"] --> marts[(Marts)]
    end
    duckdb --> stats["Statistics engine<br/>tests and one verdict"]
    stats --> cli["Command line<br/>Typer"]
    stats --> dashboard["Dashboard<br/>React, FastAPI"]
    stats --> mlflow["Past readouts<br/>MLflow, optional"]
```

- **One way to a result.** The command line, the API and the dashboard all ask
  [analysis.py](analysis.py), so they can't disagree.
- **A build adds only what is new.** There are 15 dbt models with 25 data tests. If anything but
  new events has changed, such as a model's SQL, the build notices and starts over
  ([ADR-019](docs/ADR-019-incremental-builds.md)).
- **No live event gets lost.** A message from Kafka counts as read only once the warehouse has
  stored it, and what arrives twice counts once ([ADR-020](docs/ADR-020-kafka.md)).
- **Users stay in their group,** also when the traffic split changes later
  ([ADR-014](docs/ADR-014-assignment-service.md)).

DuckDB is the only warehouse; there is no Snowflake deployment ([ADR-006](docs/ADR-006-duckdb.md)).
Where the project deliberately differs from its original spec is listed in
[ADR-008](docs/ADR-008-phase1-deviations.md).

## Statistical methods

| Method | What it is for |
|---|---|
| [Power analysis](stats_engine/power.py) | How many users it takes to find a change of a given size, and whether there are enough |
| [Welch's t-test](stats_engine/hypothesis.py) | Differences in means, with unequal variances ([ADR-001](docs/ADR-001-welch-ttest.md)) |
| [Mann-Whitney U](stats_engine/hypothesis.py) | Skewed metrics, without assuming a distribution |
| [Delta method](stats_engine/hypothesis.py) | Correct standard errors for ratios such as clicks per page view ([ADR-003](docs/ADR-003-delta-method.md)) |
| [Quantile test](stats_engine/hypothesis.py) | Percentiles such as the p95 of all page loads ([ADR-016](docs/ADR-016-load-times.md)) |
| [CUPED](stats_engine/cuped.py) | Less variance, by removing what past behavior already predicts ([ADR-002](docs/ADR-002-cuped.md)) |
| [Sequential testing](stats_engine/sequential.py) | Looking early: O'Brien-Fleming and Pocock bounds, always-valid p-values (mSPRT) ([ADR-004](docs/ADR-004-sequential-testing.md)) |
| [Multiple testing](stats_engine/multiple_testing.py) | Bonferroni, Holm and Benjamini-Hochberg corrections |
| [Bayesian A/B test](stats_engine/bayesian.py) | Beta-Binomial: the probability that treatment is better, and the expected loss ([ADR-009](docs/ADR-009-bayesian.md)) |
| [SRM check](stats_engine/srm.py) | A chi-square test of the traffic split. If it fails, the experiment is invalid ([ADR-007](docs/ADR-007-srm-hard-block.md)) |
| [Novelty check](stats_engine/novelty.py) | Does the effect wear off? Compares the weeks, and tests the difference |
| [Ship decision](stats_engine/decision.py) | One verdict, with a reason for every check ([ADR-013](docs/ADR-013-ship-decision.md)) |
| [Difference-in-differences](stats_engine/causal/did.py) | A launch in one region: errors clustered by unit, and a check for parallel trends |
| [Propensity score matching](stats_engine/causal/psm.py) | A feature that people choose to use: effect, interval and balance ([ADR-008](docs/ADR-008-phase1-deviations.md)) |
| [Synthetic control](stats_engine/causal/synthetic_control.py) | One treated market against a blend of others ([ADR-010](docs/ADR-010-synthetic-control.md)) |
| [Interference](stats_engine/interference.py) | Users who influence each other: cluster randomization and spillover ([ADR-011](docs/ADR-011-interference.md)) |

Every method with a trusted reference is checked against it: scipy and statsmodels in
[tests](tests), DoWhy and EconML in [causal_check](causal_check). CI runs all tests on every push,
with live Kafka, Postgres, Redis and MLflow, and operates the dashboard in a real browser.

## Measured results

All of these numbers were measured, on a 12-core laptop.

### One experiment from start to end

`make demo` tests a redesigned checkout button on 20,000 simulated users over 21 days, with about
228,000 events. The primary metric is the purchase rate. Differences are treatment minus control.

| Metric | Role | Difference | 95% CI | p-value | Significant |
|---|---|---|---|---|---|
| purchase_rate (delta) | primary | +0.0041 | [0.0012, 0.0071] | 0.006 | ✅ |
| ctr (delta) | guardrail | +0.0080 | [0.0055, 0.0104] | 1.3e-10 | ✅ |
| revenue (CUPED) | guardrail | +2.03 | [0.69, 3.36] | 0.003 | ✅ |
| revenue (Welch, for comparison) | | +2.04 | [0.55, 3.54] | 0.007 | ✅ |
| error_rate (delta) | guardrail | +0.0005 | [−0.0007, 0.0016] | 0.410 | |
| load_time_p95 (quantile) | guardrail | +17 ms | [−36, 69] | 0.534 | |
| conversion_rate (CUPED) | secondary | +0.0124 | [0.0027, 0.0220] | 0.012 | ✅ |
| pageviews_per_session (delta) | secondary | +0.0111 | [−0.0067, 0.0288] | 0.221 | |
| session_duration (delta) | secondary | +7.7 s | [4.3, 11.1] | 1.0e-5 | ✅ |
| load_time_p50 (quantile) | secondary | +1 ms | [−14, 16] | 0.907 | |

P-values are shown before correction. After correcting within each role (Bonferroni for
guardrails, Benjamini-Hochberg for secondary metrics) every ✅ still holds. The change was never
meant to touch errors or load times, and it doesn't. Visits get longer because more of them go on
to the checkout.

- **CUPED** removes about **20% of the variance** of revenue (past and present spending correlate
  with ρ ≈ 0.45). The 95% interval shrinks from 2.99 to 2.68, as if the experiment had run
  1.25 times as long.
- **Sequential testing:** checking daily for p < 0.05 would have stopped the experiment on day 6.
  Of the five planned looks (O'Brien-Fleming), the one on day 17 is the first that allows
  stopping. The always-valid p-value, which may be checked on any day, never drops below 0.05
  (0.17 at the end).
- **Traffic split:** 50.1% of the users are in treatment (p = 0.77), so the groups are comparable.
- **Novelty:** possible. The effect of the first week is about 1.8 times the later one, but at
  this size that could be noise (p = 0.18). So it is shown and doesn't block.
- **Verdict: keep running.** The gain is significant and no guardrail got worse, but 20,000 users
  give only 76% power to detect a 10% change in the purchase rate. The target is 80%, which takes
  about 1,000 more users per group.

### SQL: 250 times faster from the mart

`make sql-benchmark` asks for the revenue per user in each group, once from the raw events and
once from the `experiment_metrics` mart, and checks that both give the same rows.

| Raw events | From raw events | From the mart | Speedup |
|---|---|---|---|
| 228k (default demo) | 28 ms | 0.6 ms | **45×** |
| 2.28M (200,000 users) | 132 ms | 1.1 ms | **115×** |
| 11.4M (ten experiments, one is asked for) | 477 ms | 1.9 ms | **250×** |

Such short times vary from run to run. On the demo's data, the speedup is between 30× and 50×. The
dashboard's SQL Explorer measures the same on your own data, and its query plan shows where the raw
query spends its time.

### Ten million events

`make scale-benchmark` builds ten experiments with 88,000 users each. When the next day's 444,000
events have arrived, a build takes 5.8 seconds instead of the 9.5 from scratch. About 3 seconds of
both is dbt starting up.

### Right verdicts, real data, live events

- **178 of 180 simulated experiments** got the right verdict, with each of the nine metrics as the
  primary one ([how that was tested](docs/own-experiments.md#simulated-events)).
- **400,165 rows of real search logs** from Wikimedia give the same click-through rates as a
  separate query on the file ([more on that](docs/own-experiments.md#real-events)).
- **10,000 live messages per second** arrive through Kafka without a loss, while the results are
  calculated again every 5 seconds ([more on that](docs/services.md#kafka-streaming)).

## The dashboard

Six panels in React 19 and TypeScript (Vite, Tailwind, Zustand, Recharts), on a FastAPI backend.
An open page shows new results by itself, whoever had them calculated. Its colors were checked
for color-blind readers. Click a picture to see it in full size.

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/images/live-results-more.png"><img src="docs/images/live-results-more.png" alt="Charts of the p-value over time, the gain from CUPED, the power, a Bayesian comparison, and the effect day by day"></a>
      <p><b>Live Results, further down:</b> when the experiment could have stopped, what CUPED gains, whether there are enough users, the Bayesian view, and a replay day by day</p>
      <a href="docs/images/builder.png"><img src="docs/images/builder.png" alt="Forms to create an experiment, calculate its size, look up a user, and generate or import data"></a>
      <p><b>Builder:</b> experiments with their metrics, guardrails and targeting rules, and their data, imported or simulated</p>
      <a href="docs/images/interference.png"><img src="docs/images/interference.png" alt="Two tests of the same data, one of which finds an effect that isn't there, and a chart of spillover"></a>
      <p><b>Interference:</b> what goes wrong when users influence each other</p>
    </td>
    <td width="50%" valign="top">
      <a href="docs/images/causal.png"><img src="docs/images/causal.png" alt="Charts for difference-in-differences, propensity score matching and synthetic control"></a>
      <p><b>Causal:</b> three methods for changes that can't be randomized, each on an example with a known effect</p>
      <a href="docs/images/diagnostics.png"><img src="docs/images/diagnostics.png" alt="The check of the traffic split, and charts of the novelty effect, the groups' sizes and late events"></a>
      <p><b>Diagnostics:</b> the traffic split, a fading effect, the balance of the groups, and late events</p>
      <a href="docs/images/sql-explorer.png"><img src="docs/images/sql-explorer.png" alt="A funnel query with its result, and the same question timed on raw events and on the mart"></a>
      <p><b>SQL Explorer:</b> read-only queries, their plans, and raw events timed against the mart</p>
    </td>
  </tr>
</table>

## Read more

- **[Your own experiments](docs/own-experiments.md):** import real events, or simulate some
- **[Optional services](docs/services.md):** group assignment for a live app, events through Kafka,
  and past readouts in MLflow
- **[The API](docs/api.md):** every route

## For developers

```bash
make test             # the Python tests
make dashboard-test   # the dashboard in a real browser, with an API and data of its own
make causal-check     # the matching against DoWhy and EconML (separate environment)
make dbt-build        # the models and data tests; upgrades the warehouse after an update
make dbt-docs         # the lineage graph
make scale-benchmark  # ten million events (2 minutes, 2 GB, deleted afterwards)
make screenshots      # the pictures on this page
```

Tests build their own temporary warehouse, so they never touch yours. Everybody gets the same
package versions: `requirements.txt` and `dashboard/package-lock.json` list them exactly.
`make update-packages` moves the Python ones to the newest that `requirements.in` allows.

```
experimentiq/
├── simulator/            # user profiles, funnel simulator, scenarios
├── docker-compose.yml    # the optional services: Kafka, Postgres, Redis, MLflow
├── assignment_service/   # who is in which group: targeting rules, hashing, Postgres, Redis
├── warehouse/
│   ├── schema.sql        # DuckDB raw-layer DDL
│   └── dbt_project/      # staging / intermediate / marts + tests + macros
├── stats_engine/         # the statistical core (+ causal/)
├── api/                  # FastAPI backend: routers/, ws/, schemas
├── dashboard/            # React 19 + TS dashboard (Vite, Tailwind, Zustand, Recharts)
├── tests/                # oracle-checked pytest suite (stats, API, services)
├── causal_check/         # the matching against DoWhy and EconML
├── .github/workflows/    # CI: all tests with all services, dashboard lint and build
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
├── docs/                 # decision records, and pages on experiments, services and the API
├── Makefile
├── requirements.in       # what the project needs
└── requirements.txt      # the exact version of every package, made from it
```

### Decision records

Each says what was decided, why, and what it costs.

**Statistics**

- 001 [Welch's t-test over Student's](docs/ADR-001-welch-ttest.md)
- 002 [CUPED over collecting more data](docs/ADR-002-cuped.md)
- 003 [Delta method for ratio metrics](docs/ADR-003-delta-method.md)
- 004 [Sequential over fixed-horizon testing](docs/ADR-004-sequential-testing.md)
- 007 [SRM as a hard block](docs/ADR-007-srm-hard-block.md)
- 009 [Bayesian A/B testing alongside frequentist](docs/ADR-009-bayesian.md)
- 010 [Synthetic Control alongside DiD](docs/ADR-010-synthetic-control.md)
- 011 [Interference: cluster randomization + spillover](docs/ADR-011-interference.md)
- 013 [One ship decision, with reasons](docs/ADR-013-ship-decision.md)
- 016 [Load times and errors: percentiles, and lower is better](docs/ADR-016-load-times.md)

**Data and services**

- 005 [dbt over raw SQL scripts](docs/ADR-005-dbt.md)
- 006 [DuckDB for local development](docs/ADR-006-duckdb.md)
- 008 [Where the project differs from its spec](docs/ADR-008-phase1-deviations.md)
- 012 [Experiment registry: versioning + stateless assignment](docs/ADR-012-experiment-registry.md)
- 014 [The first assignment is written down and stays](docs/ADR-014-assignment-service.md)
- 015 [MLflow keeps the readouts that matter](docs/ADR-015-mlflow.md)
- 017 [Targeting rules decide who takes part, before anybody gets a group](docs/ADR-017-targeting-rules.md)
- 018 [Imported events are checked first, then it is all or nothing](docs/ADR-018-import.md)
- 019 [A build adds what is new, and starts over when that is not enough](docs/ADR-019-incremental-builds.md)
- 020 [A message counts as read only once it is stored](docs/ADR-020-kafka.md)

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

## License

[MIT](LICENSE)

---

*Built by Vatsal Patel · github.com/vatsalp2008/ExperimentIQ*
