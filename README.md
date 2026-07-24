# ExperimentIQ

**End-to-end A/B testing & causal-inference platform with a SQL-native analytics
backbone.** ExperimentIQ takes an experiment from synthetic event generation
through a dbt transformation layer to a statistically rigorous readout —
CUPED variance reduction, sequential testing, SRM hard-blocks, delta-method ratio
metrics, novelty detection, and causal inference (DiD + PSM).

> **Status — Phases 1–2 complete.** Ships the tested analytical spine (warehouse
> + dbt models + event simulator + statistical engine + CLI) **and** a FastAPI
> backend with experiment CRUD, a results/health API, and a live-metrics
> WebSocket — all verified end-to-end (38 tests green). Kafka streaming and the
> React dashboard are later phases (see [ADR-008](docs/ADR-008-phase1-deviations.md)).

---

## Architecture (Phase 1)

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
straight into DuckDB (zero infra). A Kafka sink drops in behind the same
interface later without changing the simulator.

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
| SRM detection | `stats_engine/srm.py` | Chi-square hard block on split mismatch ([ADR-007](docs/ADR-007-srm-hard-block.md)) |
| Novelty detection | `stats_engine/novelty.py` | Weekly effect decay analysis |
| Causal: DiD | `stats_engine/causal/did.py` | Difference-in-Differences via OLS |
| Causal: PSM | `stats_engine/causal/psm.py` | Propensity-score matching, ATT + balance |

Every method with a trusted reference is validated against it (scipy /
statsmodels) in `tests/` — **31 tests, all green**.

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
- **Novelty:** **detected** — week-0 effect is ~1.8× the stabilised effect, so
  the platform recommends running longer before shipping (the intended "don't
  ship on week-1 numbers" guardrail).
- **Decision:** *not yet* — significant and CUPED-confirmed, but novelty is still
  present.

**SQL optimization** (`make sql-benchmark`): the pre-aggregated `experiment_metrics`
mart is **~7× faster** than the naive raw-events ⨝ assignments query at this data
scale; the speedup grows with event volume.

---

## API (Phase 2)

`make api` starts the FastAPI backend at `http://localhost:8000` (interactive
docs at `/docs`). Backed by the same DuckDB warehouse — no extra services.

| Method | Route | Purpose |
|---|---|---|
| GET | `/experiments` · `/experiments/{id}` | List / fetch experiment config |
| POST | `/experiments` | Create an experiment (status `draft`) |
| POST | `/experiments/{id}/{start\|stop\|archive}` | Lifecycle transition |
| GET | `/results/{id}` | Full statistical readout (SRM, Welch, CUPED, delta, sequential, novelty, corrected) |
| GET | `/health` · `/health/srm/{id}` | Service liveness · SRM pre-check |
| WS | `/ws/experiments/{id}/live` | Streams cumulative metrics day-by-day |

The `/results` endpoint reuses `analysis.py` — the same orchestration the CLI
uses — so the API and CLI can never disagree.

## Quick start

Requires **Python 3.12** ([why](docs/ADR-008-phase1-deviations.md)).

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
make test             # statistical + API unit tests
make dbt-docs         # lineage graph
```

---

## Project structure

```
experimentiq/
├── simulator/            # user profiles, funnel simulator, pluggable sink
├── assignment_service/   # consistent-hashing assignment + eligibility (service later)
├── warehouse/
│   ├── schema.sql        # DuckDB raw-layer DDL
│   └── dbt_project/      # staging / intermediate / marts + tests + macros
├── stats_engine/         # the statistical core (+ causal/)
├── api/                  # FastAPI backend: routers/, ws/, schemas, db
├── tests/                # oracle-checked pytest suite (stats + API)
├── analysis.py           # orchestration (shared by CLI and API)
├── cli.py                # Typer CLI
├── docs/                 # ADR-001 … ADR-008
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

---

## References

- Deng, Xu, Kohavi, Walker (2013). *Improving the Sensitivity of Online
  Controlled Experiments by Utilizing Pre-Experiment Data* (CUPED).
- Johari, Pekelis, Walsh (2015). *Always Valid Inference: Bringing Sequential
  Analysis to A/B Testing* (mSPRT).
- O'Brien & Fleming (1979). *A Multiple Testing Procedure for Clinical Trials.*
- Benjamini & Hochberg (1995). *Controlling the False Discovery Rate.*

---

*Built by Vatsal Patel · github.com/vatsalp2008/ExperimentIQ*
