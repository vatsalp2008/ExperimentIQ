# ExperimentIQ

[![CI](https://github.com/vatsalp2008/ExperimentIQ/actions/workflows/ci.yml/badge.svg)](https://github.com/vatsalp2008/ExperimentIQ/actions/workflows/ci.yml)

**End-to-end A/B testing & causal-inference platform with a SQL-native analytics
backbone.** ExperimentIQ takes an experiment from synthetic event generation
through a dbt transformation layer to a statistically rigorous readout —
CUPED variance reduction, sequential testing, SRM hard-blocks, delta-method ratio
metrics, novelty detection, and causal inference (DiD + PSM).

> **Status:** works end to end — simulator → DuckDB (directly, or streamed through
> Kafka) → dbt → statistics → API and six-panel dashboard. DuckDB is the only
> warehouse; there is no Snowflake deployment. Deliberate differences from the
> original spec are listed in [ADR-008](docs/ADR-008-phase1-deviations.md).

---

## Architecture

```
[Event Simulator] ── pluggable EventSink ──► [DuckDB raw layer]
  100k-scale users, funnel, treatment lift,        raw.events / assignments /
  novelty decay, seasonality, bots, late arrivals   experiments / user_covariates
                                                          │
                                                          ▼
                                              [dbt transformation layer]
                                              staging → intermediate → marts
                                              (13 models, 21 data tests)
                                                          │
                                                          ▼
                                              [Statistical engine]  ◄── CLI / analysis.py
                                              power · welch · delta-method · CUPED ·
                                              sequential (OBF/Pocock/mSPRT) ·
                                              multiple-testing · SRM · novelty ·
                                              causal (DiD, PSM)
```

The event transport is an `EventSink` interface; the default `DuckDBSink` loads
straight into DuckDB (zero infra), and `KafkaSink` streams the same events through
a Kafka topic instead.

---

## Statistical methods

| Method | Module | One-liner |
|---|---|---|
| Power / sample size | `stats_engine/power.py` | Required N for a target MDE + runtime power check |
| Welch's t-test | `stats_engine/hypothesis.py` | Difference in means, unequal variance ([ADR-001](docs/ADR-001-welch-ttest.md)) |
| Mann-Whitney U | `stats_engine/hypothesis.py` | Non-parametric test for skewed metrics |
| Delta method | `stats_engine/hypothesis.py` | Correct SEs for ratio metrics ([ADR-003](docs/ADR-003-delta-method.md)) |
| CUPED | `stats_engine/cuped.py` | Pre-experiment covariate variance reduction ([ADR-002](docs/ADR-002-cuped.md)) |
| Sequential testing | `stats_engine/sequential.py` | O'Brien-Fleming / Pocock boundaries + mSPRT ([ADR-004](docs/ADR-004-sequential-testing.md)) |
| Multiple testing | `stats_engine/multiple_testing.py` | Bonferroni / Holm / Benjamini-Hochberg |
| Bayesian A/B | `stats_engine/bayesian.py` | Beta-Binomial: P(treatment>control), credible interval, expected loss ([ADR-009](docs/ADR-009-bayesian.md)) |
| SRM detection | `stats_engine/srm.py` | Chi-square hard block on split mismatch ([ADR-007](docs/ADR-007-srm-hard-block.md)) |
| Novelty detection | `stats_engine/novelty.py` | Weekly effect decay, tested for significance |
| Ship decision | `stats_engine/decision.py` | One verdict with a reason for every check ([ADR-013](docs/ADR-013-ship-decision.md)) |
| Causal: DiD | `stats_engine/causal/did.py` | Difference-in-Differences via OLS |
| Causal: PSM | `stats_engine/causal/psm.py` | Propensity-score matching, ATT + balance |
| Causal: Synthetic Control | `stats_engine/causal/synthetic_control.py` | Donor-weighted control for one treated unit ([ADR-010](docs/ADR-010-synthetic-control.md)) |
| Interference | `stats_engine/interference.py` | Cluster randomization + design effect + spillover detection ([ADR-011](docs/ADR-011-interference.md)) |

Every method with a trusted reference is validated against it (scipy /
statsmodels) in `tests/`. Tests build their own temporary warehouse, so they never
touch yours. CI runs the whole suite on every push, including the dbt build and a
live Kafka broker.

---

## Demo results

Numbers below are from the default run (20,000 users, 21 days, ~228k events;
reproduce with `make demo`). They are the *measured* values, not aspirations.

**Treatment effect (checkout CTA redesign):**

| Metric | Δ (treatment − control) | 95% CI | p-value | Significant |
|---|---|---|---|---|
| revenue (Welch) | +2.04 | [0.55, 3.54] | 0.007 | ✅ |
| revenue (CUPED) | +2.03 | [0.69, 3.37] | 0.003 | ✅ |
| purchase_rate (delta) | +0.0041 | [0.0012, 0.0071] | 0.006 | ✅ |
| ctr (delta) | +0.0080 | [0.0055, 0.0104] | 1.3e-10 | ✅ |

- **CUPED:** covariate correlation ρ≈0.45 → **~20% variance reduction** on
  revenue; the 95% CI tightens from width 2.99 → 2.68 (equivalent to running the
  experiment ~1.25× longer, for free).
- **SRM:** observed split 0.501 (p=0.77) → passes; arms comparable.
- **Novelty:** **possible** — the first-week effect is ~1.8× the later effect, but
  at this size that could be noise (p=0.18), so it is shown and does not block.
- **Decision:** **keep running** — the gain is significant, but 20,000 users give
  only 55% power to detect a 10% change in revenue (the target is 80%).

The verdict is one of *ship*, *keep running*, *do not ship* or *invalid*, and
always lists the checks behind it ([ADR-013](docs/ADR-013-ship-decision.md)).

**SQL optimization** (`make sql-benchmark`): "revenue per user, per variant",
answered from raw events and from the `experiment_metrics` mart. The benchmark
checks that both queries return the same rows before it reports a speedup.

| Raw events | From raw events | From the mart | Speedup |
|---|---|---|---|
| 228k (default demo) | 30 ms | 0.55 ms | **55×** |
| 2.28M (200,000 users) | 144 ms | 1.5 ms | **93×** |

Best of repeated runs on a 12-core laptop.

---

## API

`make api` starts the FastAPI backend at `http://localhost:8000` (interactive
docs at `/docs`). Backed by the same DuckDB warehouse — no extra services.

| Method | Route | Purpose |
|---|---|---|
| GET | `/experiments` · `/experiments/{id}` | List / fetch experiment config |
| POST | `/experiments` | Create an experiment (status `draft`) |
| POST | `/experiments/{id}/{start\|stop\|archive}` | Lifecycle transition |
| GET | `/results/{id}` | Full statistical readout (SRM, Welch, CUPED, delta, sequential, novelty, corrected) |
| GET | `/health` · `/health/srm/{id}` | Service liveness · SRM pre-check |
| GET | `/registry/experiments` · `/…/{id}/versions` | Versioned definitions + history |
| POST | `/registry/experiments/{id}/versions` | Publish a new config version |
| GET | `/assign/{id}/{user}` · `/users/{user}/assignments` | Stateless variant lookup (consistent hashing) |
| WS | `/ws/experiments/{id}/live` | Streams cumulative metrics day-by-day |

The `/results` endpoint reuses `analysis.py` — the same orchestration the CLI
uses — so the API and CLI can never disagree.

## Dashboard

A **React 19 + TypeScript** dashboard (Vite + Tailwind + Zustand + Recharts) with
six panels, talking to the FastAPI backend. Chart colors use a CVD-validated
palette (control = blue, treatment = orange; status colors ship with icon+label).

```bash
make api               # terminal A: backend on :8000
make dashboard-install # once
make dashboard         # terminal B: Vite dev server (opens on :5173+)
```

Panels: **Builder** (list/create experiments, lifecycle actions, power calculator),
**Live Results** (metric deltas + CI bars, CUPED toggle, sequential bounds, BH
correction, a frequentist-vs-Bayesian comparison, safe-to-ship verdict, live
WebSocket replay), **Diagnostics** (SRM,
novelty-decay curve, assignment balance over time), **Causal** (DiD, PSM with a
covariate-balance chart, and Synthetic Control with a treated-vs-synthetic
trajectory), **Interference** (cluster-randomization design effect + spillover
scatter), and **SQL Explorer** (read-only queries against DuckDB).

## Kafka streaming

The event transport is pluggable: the default `DuckDBSink` writes straight to the
warehouse, and `KafkaSink` publishes the event stream to a Kafka topic instead.
A single-broker **KRaft** Kafka runs via Docker Compose (no ZooKeeper).

```bash
make up                # start the Kafka broker (localhost:9092)
make kafka-roundtrip   # seed dims → produce events → consume → DuckDB (one shot)
# or, the "real" two-terminal streaming flow:
make kafka-seed        # dimension tables → DuckDB
make kafka-consume     # terminal A: drain the topic into DuckDB
make kafka-produce     # terminal B: stream events to the topic
make down              # stop the broker
```

The streamed data flows through the *same* dbt models and statistical engine, so
`make dbt-build && make run-experiment` produces an identical readout to the
direct path. A test sends simulated events through a real broker and checks that
every column comes back unchanged.

## Quick start

Requires **Python 3.12** ([why](docs/ADR-008-phase1-deviations.md)) and Docker
(for the optional Kafka path).

```bash
make install          # venv + dependencies
make demo             # seed → dbt build → statistical readout
make api              # start the FastAPI backend (/docs for Swagger UI)
```

Or step by step:

```bash
make seed             # simulate events into DuckDB
make dbt-build        # run all dbt models + data tests
make run-experiment   # full statistical readout
make sql-benchmark    # naive vs. mart query timing
make causal-demo      # DiD + PSM
make test             # the full test suite
make dbt-docs         # lineage graph
```

---

## Project structure

```
experimentiq/
├── simulator/            # user profiles, funnel simulator, pluggable sink, kafka_io
├── docker-compose.yml    # single-broker Kafka (KRaft) for the streaming path
├── assignment_service/   # consistent-hashing assignment + eligibility rules
├── warehouse/
│   ├── schema.sql        # DuckDB raw-layer DDL
│   └── dbt_project/      # staging / intermediate / marts + tests + macros
├── stats_engine/         # the statistical core (+ causal/)
├── api/                  # FastAPI backend: routers/, ws/, schemas, db
├── dashboard/            # React 19 + TS dashboard (Vite, Tailwind, Zustand, Recharts)
├── tests/                # oracle-checked pytest suite (stats + API + Kafka)
├── .github/workflows/    # CI: tests, dbt build, Kafka, dashboard lint + build
├── analysis.py           # orchestration (shared by CLI and API)
├── cli.py                # Typer CLI
├── benchmark.py          # raw-events vs. mart timing (shared by CLI and API)
├── registry.py           # experiment version history
├── dbt_build.py          # runs dbt from Python
├── docs/                 # architecture decision records (ADRs)
├── Makefile
└── requirements.txt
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

---

## References

- Deng, Xu, Kohavi, Walker (2013). *Improving the Sensitivity of Online
  Controlled Experiments by Utilizing Pre-Experiment Data* (CUPED).
- Johari, Pekelis, Walsh (2015). *Always Valid Inference: Bringing Sequential
  Analysis to A/B Testing* (mSPRT).
- O'Brien & Fleming (1979). *A Multiple Testing Procedure for Clinical Trials.*
- Benjamini & Hochberg (1995). *Controlling the False Discovery Rate.*
- Stucchio (2015). *Bayesian A/B Testing at VWO* (expected-loss decision rule).
- Abadie, Diamond, Hainmueller (2010). *Synthetic Control Methods for Comparative
  Case Studies.*

---

*Built by Vatsal Patel · github.com/vatsalp2008/ExperimentIQ*
