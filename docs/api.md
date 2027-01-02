# The API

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
| GET | `/assign/{id}/{user}` · `/users/{user}/assignments` | The variant a user has, or whether they could take part and what they would get. It only looks; the [assignment service](services.md#assignment-service) assigns |
| WS | `/ws/updates` | Says when the results were calculated: right away, and again after every build |
| WS | `/ws/experiments/{id}/live` | Replays the primary metric's effect and its interval, day by day |

The `/results` endpoint reuses `analysis.py` — the same orchestration the CLI
uses — so the API and CLI can never disagree.

The API has no login and is meant for your own computer. It answers programs and pages from
`localhost`, and refuses requests that come from other websites.
