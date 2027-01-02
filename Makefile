# ExperimentIQ — reproducible dev workflow. Run `make help` for the list.

VENV      := .venv
PY        := $(VENV)/bin/python
PIP       := $(VENV)/bin/pip
DBT       := $(VENV)/bin/dbt
DBT_DIR   := warehouse/dbt_project
DUCKDB    := $(CURDIR)/experimentiq.duckdb
DBT_ENV   := EXPERIMENTIQ_DUCKDB=$(DUCKDB) DBT_PROFILES_DIR=$(CURDIR)/$(DBT_DIR)

.PHONY: help install update-packages seed simulate dbt-run dbt-test dbt-build dbt-docs \
        run-experiment results sql-benchmark scale-benchmark causal-demo causal-check power \
        test demo \
        api up down assignments sync-assignments kafka-consume \
        dashboard dashboard-install dashboard-test screenshots

help:  ## Show available commands
	@grep -E '^[a-zA-Z_ -]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-17s\033[0m %s\n", $$1, $$2}'

install:  ## Create venv (Python 3.12) and install the exact versions in requirements.txt
	python3.12 -m venv $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt

# Newer versions arrive only this way, so CI can't start to fail by itself. Needs uv
# (https://docs.astral.sh/uv). Afterwards: make install, make test, commit both files.
update-packages:  ## Rewrite both requirements.txt with the newest versions that are allowed
	for dir in . causal_check; do \
		uv pip compile $$dir/requirements.in --output-file $$dir/requirements.txt --upgrade \
			--universal --python-version 3.12 --custom-compile-command "make update-packages" \
			|| exit 1; \
	done

seed simulate:  ## Start over: a new warehouse with only the demo experiment
	$(PY) cli.py seed

# Not dbt directly: the command first adds what an older warehouse lacks.
dbt-run:  ## Run all dbt models
	$(PY) cli.py dbt run

dbt-test:  ## Run all dbt data-quality tests
	$(PY) cli.py dbt test

dbt-build:  ## Run models + tests together
	$(PY) cli.py dbt build

dbt-docs:  ## Generate and serve dbt docs (lineage graph)
	cd $(DBT_DIR) && $(DBT_ENV) ../../$(DBT) docs generate
	cd $(DBT_DIR) && $(DBT_ENV) ../../$(DBT) docs serve

run-experiment:  ## Full statistical readout for the demo experiment
	$(PY) cli.py run-experiment

results:  ## Alias for run-experiment
	$(PY) cli.py results

sql-benchmark:  ## Same question from raw events vs. the mart, timed
	$(PY) cli.py sql-benchmark

scale-benchmark:  ## Builds and queries with ten million events, in a temporary warehouse
	$(PY) scale_benchmark.py

causal-demo:  ## DiD + PSM on the warehouse
	$(PY) cli.py causal-demo

power:  ## Sample-size calculator
	$(PY) cli.py power

test:  ## Run the full test suite
	$(PY) -m pytest

causal-check:  ## Compare the matching with DoWhy and EconML (installs them first, 800 MB)
	test -d causal_check/.venv || python3.12 -m venv causal_check/.venv
	causal_check/.venv/bin/pip install --quiet -r causal_check/requirements.txt
	causal_check/.venv/bin/python -m pytest causal_check

demo: seed dbt-build run-experiment  ## End-to-end: seed -> dbt -> results

api:  ## Start the FastAPI backend (http://localhost:8000/docs)
	$(VENV)/bin/uvicorn api.main:app --reload --port 8000

# --- Optional services (Docker) -----------------------------------------------
up:  ## Start Kafka, Postgres, Redis and MLflow, and wait until they are ready
	docker compose up -d --wait
	@echo "Ready. Next: make assignments, make kafka-consume, or open http://localhost:5001 (MLflow)"

down:  ## Stop and remove them (their data is kept, except for the cache)
	docker compose down

# --- Assignment service -------------------------------------------------------
assignments:  ## Start the assignment service (http://localhost:8001/docs)
	$(VENV)/bin/uvicorn assignment_service.main:app --port 8001

sync-assignments:  ## Copy the service's assignment log into the warehouse, without Kafka
	$(PY) cli.py sync-assignments

# --- Kafka streaming ----------------------------------------------------------
# To send something: python cli.py kafka-produce --help
kafka-consume:  ## Load what arrives in Kafka, and keep the results up to date
	$(PY) cli.py kafka-consume --follow

# --- React dashboard ----------------------------------------------------------
# `npm install` would rewrite the lockfile, and with npm 11 CI then can't use it.
dashboard-install:  ## Install dashboard npm dependencies
	cd dashboard && npm ci

dashboard:  ## Start the React dashboard dev server (needs `make api` running)
	cd dashboard && npm run dev

# The browser is downloaded once, to a folder outside the project.
dashboard-test:  ## Operate the dashboard in a browser, with an API and data of its own
	cd dashboard && npx playwright install --only-shell chromium && npm test

screenshots:  ## Take the README's pictures again (docs/images), with the demo's data
	cd dashboard && npx playwright install --only-shell chromium \
		&& npx playwright test --config screenshots.config.ts
