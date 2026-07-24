# ExperimentIQ — reproducible dev workflow.
# Phase 1: warehouse + dbt + simulator + stats engine + CLI.
# Kafka / FastAPI / React targets are stubbed until their phases land.

VENV      := .venv
PY        := $(VENV)/bin/python
PIP       := $(VENV)/bin/pip
DBT       := $(VENV)/bin/dbt
DBT_DIR   := warehouse/dbt_project
DUCKDB    := $(CURDIR)/experimentiq.duckdb
DBT_ENV   := EXPERIMENTIQ_DUCKDB=$(DUCKDB) DBT_PROFILES_DIR=$(CURDIR)/$(DBT_DIR)

.PHONY: help install seed simulate dbt-run dbt-test dbt-build dbt-docs \
        run-experiment results sql-benchmark causal-demo power test demo \
        api up down dashboard

help:  ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install:  ## Create venv (Python 3.12) and install dependencies
	python3.12 -m venv $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt

seed simulate:  ## Simulate events and load the DuckDB raw layer
	$(PY) cli.py seed

dbt-run:  ## Run all dbt models
	cd $(DBT_DIR) && $(DBT_ENV) ../../$(DBT) run

dbt-test:  ## Run all dbt data-quality tests
	cd $(DBT_DIR) && $(DBT_ENV) ../../$(DBT) test

dbt-build:  ## Run models + tests together
	cd $(DBT_DIR) && $(DBT_ENV) ../../$(DBT) build

dbt-docs:  ## Generate and serve dbt docs (lineage graph)
	cd $(DBT_DIR) && $(DBT_ENV) ../../$(DBT) docs generate
	cd $(DBT_DIR) && $(DBT_ENV) ../../$(DBT) docs serve

run-experiment:  ## Full statistical readout for the demo experiment
	$(PY) cli.py run-experiment

results:  ## Alias for run-experiment
	$(PY) cli.py results

sql-benchmark:  ## Naive raw-join vs. mart query timing
	$(PY) cli.py sql-benchmark

causal-demo:  ## DiD + PSM on the warehouse
	$(PY) cli.py causal-demo

power:  ## Sample-size calculator
	$(PY) cli.py power

test:  ## Run the statistical unit tests
	$(PY) -m pytest

demo: seed dbt-build run-experiment  ## End-to-end: seed -> dbt -> results

api:  ## Start the FastAPI backend (http://localhost:8000/docs)
	$(VENV)/bin/uvicorn api.main:app --reload --port 8000

# --- Deferred to later phases -------------------------------------------------
up down dashboard:
	@echo "'$@' arrives in a later phase (Kafka / React). See README."
