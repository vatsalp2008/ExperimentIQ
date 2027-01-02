"""Shared fixtures. Tests NEVER touch the developer's own data.

``config.py`` reads these environment variables once, at import time, so they have to
be set here, before pytest imports any test module.
"""
import os
import shutil
import tempfile
import uuid
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="experimentiq-tests-"))
os.environ["EXPERIMENTIQ_DUCKDB"] = str(_TMP / "test.duckdb")
_POSTGRES = "postgresql://experimentiq:experimentiq@127.0.0.1:5433/"
_TEST_DATABASE = f"test_{uuid.uuid4().hex[:12]}"
os.environ["EXPERIMENTIQ_POSTGRES_URL"] = _POSTGRES + _TEST_DATABASE
os.environ["EXPERIMENTIQ_REDIS_URL"] = "redis://127.0.0.1:6380/15"
os.environ["EXPERIMENTIQ_MLFLOW_URL"] = ""          # off, except for the tests about it
os.environ["EXPERIMENTIQ_KAFKA_BOOTSTRAP"] = ""     # the same

import duckdb  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from config import DUCKDB_PATH, ROOT  # noqa: E402
from dbt_build import run_dbt_build  # noqa: E402

# Big enough for the demo effect to show, small enough to seed in a second.
# (At 3,000 users the hash split happens to trip the 1% SRM threshold.)
N_USERS, N_DAYS = 6_000, 21


def pytest_sessionfinish():
    shutil.rmtree(_TMP, ignore_errors=True)


def _require(name: str, reachable: bool) -> None:
    """Skip a test whose optional service is down.

    CI starts every service first and sets this variable, so there a missing
    service fails the run instead of quietly skipping the test.
    """
    if reachable:
        return
    message = f"{name} is not running (start it with `make up`)"
    if os.environ.get("EXPERIMENTIQ_REQUIRE_SERVICES"):
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture
def kafka(monkeypatch):
    """Kafka switched on, with topics that are deleted after the test."""
    from confluent_kafka.admin import AdminClient

    import kafka_io
    import kafka_load

    monkeypatch.setattr(kafka_io, "KAFKA_BOOTSTRAP", "127.0.0.1:9092")
    _require("Kafka", kafka_io.is_up())
    name = f"test-{uuid.uuid4().hex[:12]}"
    topics = [f"{name}-events", f"{name}-assignments"]
    monkeypatch.setattr(kafka_io, "EVENTS", topics[0])
    monkeypatch.setattr(kafka_io, "ASSIGNMENTS", topics[1])
    monkeypatch.setattr(kafka_load, "_READER", name)
    kafka_io.create_topics()
    yield
    admin = AdminClient({"bootstrap.servers": "127.0.0.1:9092"})
    for deleted in (admin.delete_topics(topics), admin.delete_consumer_groups([name])):
        for answer in deleted.values():
            answer.exception()          # wait for it. There is no reader if nothing was read.


@pytest.fixture
def postgres():
    """An empty database, for one test."""
    import psycopg

    try:
        admin = psycopg.connect(_POSTGRES + "experimentiq", autocommit=True, connect_timeout=2)
    except psycopg.OperationalError:
        _require("Postgres", False)
    with admin:
        admin.execute(f"create database {_TEST_DATABASE}")
        yield
        admin.execute(f"drop database {_TEST_DATABASE} with (force)")


@pytest.fixture
def redis_server():
    from assignment_service import settings

    _require("Redis", settings.cache_is_up())


@pytest.fixture
def mlflow(monkeypatch):
    """Recording switched on, in a folder that is deleted after the test."""
    import tracking

    monkeypatch.setattr(tracking, "MLFLOW_URL", "http://127.0.0.1:5001")
    _require("MLflow", tracking._is_up())
    folder = f"test_{uuid.uuid4().hex[:12]}"
    monkeypatch.setattr(tracking, "_FOLDER", folder)
    client = tracking._load_mlflow().MlflowClient(tracking.MLFLOW_URL)
    yield client
    for experiment in client.search_experiments(filter_string=f"name LIKE '{folder}/%'"):
        client.delete_experiment(experiment.experiment_id)


@pytest.fixture(scope="session")
def warehouse():
    """The demo experiment, simulated and built by dbt into a temporary DuckDB."""
    from simulator.ecommerce_simulator import (
        SimConfig, build_assignments, build_experiment_row,
        build_experiment_version_row, generate_events,
    )
    from simulator.sink import DuckDBSink
    from simulator.user_profiles import generate_covariates, generate_users

    cfg = SimConfig(n_users=N_USERS, n_days=N_DAYS)
    users = generate_users(cfg.n_users)
    assignments = build_assignments(users, cfg)
    sink = DuckDBSink(reset=True)
    sink.write("experiments", build_experiment_row(cfg))
    sink.write("experiment_versions", build_experiment_version_row(cfg))
    sink.write("user_covariates", generate_covariates(users))
    sink.write("assignments", assignments)
    sink.write("events", generate_events(users, assignments, cfg))
    sink.close()

    run_dbt_build(DUCKDB_PATH, work_dir=_TMP)
    DUCKDB_PATH.chmod(0o444)            # tests that change something get a copy


@pytest.fixture
def warehouse_copy(warehouse, tmp_path, monkeypatch):
    """The same warehouse again, for a test that changes something in it. No other test may
    see that."""
    import db

    path = tmp_path / DUCKDB_PATH.name      # dbt's views only work under this name
    shutil.copyfile(DUCKDB_PATH, path)      # the contents only, the copy can be changed
    monkeypatch.setattr(db, "DUCKDB_PATH", path)
    return path


@pytest.fixture
def make_experiment(tmp_path, monkeypatch):
    """Write a hand-made experiment straight into the marts the analysis reads.

    Skipping the simulator and dbt makes the true effect exact, so a test can say
    "treatment is worse by this much" and check what the platform decides.
    """
    import db
    from stats_engine.metrics import CATALOG

    def make(
        *, n_users=20_000, split=0.5, observed_split=None, lift=0.0, ctr_lift=0.0,
        load_lift=0.0, pages_measured=True, primary="revenue", guardrails=("ctr",),
        days=21, daily_lift=None, min_effect=0.10, seed=0,
    ) -> str:
        """``lift`` is the relative effect on purchases and revenue, ``ctr_lift`` the
        one on clicks, ``load_lift`` the one on load times. ``daily_lift`` is an
        improvement of every metric, day by day."""
        rng = np.random.default_rng(seed)
        share = split if observed_split is None else observed_split
        n_t = round(n_users * share)
        variant = np.array(["treatment"] * n_t + ["control"] * (n_users - n_t))
        up = np.where(variant == "treatment", 1 + lift, 1.0)
        sessions = 1 + rng.poisson(3, n_users)
        purchases = rng.binomial(sessions, np.clip(0.10 * up, 0, 1))
        pre = rng.gamma(2.0, 10.0, n_users)
        pageviews = sessions + rng.poisson(1.5 * sessions)
        metrics = pd.DataFrame({
            "user_id": [f"u{i}" for i in range(n_users)],
            "experiment_id": "exp_test",
            "variant": variant,
            "sessions": sessions,
            "purchases": purchases,
            "revenue": purchases * (20 + pre) * rng.lognormal(0, 0.2, n_users),
            "converted": (purchases > 0).astype(int),
            "clicks": rng.binomial(pageviews, 0.06 * (1 + ctr_lift * (variant == "treatment"))),
            "pageviews": pageviews,
            "pre_exp_revenue": pre,
        })

        # Page loads. They have random numbers of their own, so that adding them left
        # the data of every other test as it was.
        page_rng = np.random.default_rng([seed, 1])
        checked = pageviews if pages_measured else 0 * pageviews
        usual_ms = 900 * page_rng.lognormal(0, 0.35, n_users) * (
            1 + load_lift * (variant == "treatment"))
        load_ms = np.repeat(usual_ms, checked) * page_rng.lognormal(0, 0.45, checked.sum())
        metrics = metrics.assign(
            session_seconds=sessions * page_rng.gamma(2.0, 60.0, n_users),
            checked_pageviews=checked,
            page_errors=page_rng.binomial(checked, 0.015),
            load_times=np.split(load_ms, np.cumsum(checked)[:-1]),
        )

        # Daily value of every metric: a flat lift, or the caller's day-by-day one.
        per_day = np.full(days, lift) if daily_lift is None else np.asarray(daily_lift)
        dates = pd.date_range("2026-06-01", periods=days)
        series = pd.concat([
            pd.DataFrame({
                "variant": arm, "event_date": dates,
                **{m.name: 0.10 * (1 + m.gain(up)) + rng.normal(0, 5e-4, days)
                   for m in CATALOG.values()},
            })
            for arm, up in (("control", 0.0), ("treatment", per_day))
        ]).assign(experiment_id="exp_test")

        path = tmp_path / f"{len(list(tmp_path.iterdir()))}.duckdb"   # one per call
        con = duckdb.connect(str(path))
        con.execute((ROOT / "warehouse" / "schema.sql").read_text())
        con.execute(
            "insert into raw.experiments by name select 'exp_test' as experiment_id, "
            "'Test' as name, ? as primary_metric, ? as guardrail_metrics, "
            "? as traffic_split, ? as min_effect, 'running' as status",
            [primary, list(guardrails), split, min_effect],
        )
        con.register("m", metrics)
        con.execute("create table experiment_metrics as select * from m")
        con.register("s", series)
        con.execute("create table metric_timeseries as select * from s")
        con.close()
        monkeypatch.setattr(db, "DUCKDB_PATH", path)
        return "exp_test"

    return make
