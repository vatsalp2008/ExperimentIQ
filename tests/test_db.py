"""The connection rules: readers share the warehouse, a writer has it alone, and
whoever comes too early waits instead of failing."""
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import duckdb
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import analysis
import db
from dbt_build import run_dbt_build
from simulator.sink import insert


@pytest.fixture
def small_warehouse(tmp_path, monkeypatch):
    path = tmp_path / "small.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute("create table t (n integer)")
    monkeypatch.setattr(db, "DUCKDB_PATH", path)
    return path


def _count_rows() -> int:
    with db.read_conn() as con:
        return con.execute("select count(*) from t").fetchone()[0]


def _assert_waiting(future) -> None:
    with pytest.raises(TimeoutError):
        future.result(timeout=0.3)


def test_a_reader_waits_for_a_write_to_finish(small_warehouse):
    """Regression: DuckDB refuses to open a file for reading while the same process
    writes to it, so opening the dashboard during a load gave an error."""
    writing, finish = threading.Event(), threading.Event()

    def write():
        with db.write_conn() as con:
            con.execute("insert into t values (1)")
            writing.set()
            finish.wait(10)

    with ThreadPoolExecutor() as pool:
        writer = pool.submit(write)
        assert writing.wait(5)
        reader = pool.submit(_count_rows)
        _assert_waiting(reader)
        finish.set()
        writer.result(timeout=5)
        assert reader.result(timeout=5) == 1      # and it sees what was written


def test_readers_do_not_wait_for_each_other(small_warehouse):
    everyone_is_reading = threading.Barrier(4)    # opens only if all four are inside

    def read():
        with db.read_conn():
            everyone_is_reading.wait(timeout=5)

    with ThreadPoolExecutor() as pool:
        for reader in [pool.submit(read) for _ in range(4)]:
            reader.result(timeout=10)


def test_readers_are_shut_in_when_they_connect_and_not_later(small_warehouse, monkeypatch):
    """Regression: running SET on every connection killed the process now and then, when
    several requests arrived together. That is too rare to provoke in a test."""
    connect, configs = duckdb.connect, []

    def spy(*args, **options):
        configs.append(options["config"])
        return connect(*args, **options)

    monkeypatch.setattr(duckdb, "connect", spy)
    with db.read_conn() as con:
        assert con.execute("select current_setting('enable_external_access')").fetchone() == (False,)
    assert configs == [{"enable_external_access": "false"}]


def test_threads_take_turns_to_open_the_warehouse(small_warehouse, monkeypatch):
    """Regression: DuckDB hands the second thread a database that the first is still setting
    up. Then it can't read a data frame, which made an import fail now and then."""
    connect, opening = duckdb.connect, threading.Lock()

    def slow(*args, **options):
        assert opening.acquire(blocking=False), "another thread is still opening it"
        try:
            time.sleep(0.01)
            return connect(*args, **options)
        finally:
            opening.release()

    monkeypatch.setattr(duckdb, "connect", slow)
    with ThreadPoolExecutor() as pool:
        for count in [pool.submit(_count_rows) for _ in range(8)]:
            assert count.result(timeout=10) == 0


def test_a_waiting_writer_goes_before_new_readers(small_warehouse):
    reading, finish = threading.Event(), threading.Event()

    def read_slowly():
        with db.read_conn():
            reading.set()
            finish.wait(10)

    def write():
        with db.write_conn() as con:
            con.execute("insert into t values (1)")

    with ThreadPoolExecutor() as pool:
        first = pool.submit(read_slowly)
        assert reading.wait(5)
        writer = pool.submit(write)
        _assert_waiting(writer)
        second = pool.submit(_count_rows)         # arrives after the writer
        _assert_waiting(second)
        finish.set()
        first.result(timeout=5)
        writer.result(timeout=5)
        assert second.result(timeout=5) == 1


def test_a_failed_write_leaves_nothing_behind(small_warehouse):
    with pytest.raises(RuntimeError, match="halfway"):
        with db.write_conn() as con:
            con.execute("insert into t values (1)")
            raise RuntimeError("halfway")
    assert _count_rows() == 0


def test_a_failed_save_says_why(small_warehouse):
    """Regression: with a full disk, all anybody saw was "cannot rollback"."""
    with duckdb.connect(str(small_warehouse)) as other:
        other.execute("create table once (n integer primary key)")
        with pytest.raises(duckdb.TransactionException, match="duplicate key"):
            with db.write_conn() as con:
                con.execute("insert into once values (1)")
                other.execute("insert into once values (1)")      # and is saved first


def test_another_program_is_waited_for_but_not_forever(small_warehouse, monkeypatch):
    other = subprocess.Popen(
        [sys.executable, "-c",
         "import duckdb, sys; con = duckdb.connect(sys.argv[1]); print('open', flush=True); "
         "sys.stdin.read()", str(small_warehouse)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert other.stdout.readline().strip() == "open"
        with monkeypatch.context() as m:
            m.setattr(db, "OTHER_PROCESS_TIMEOUT_S", 0.2)
            with pytest.raises(db.WarehouseUnavailable, match="Another program"):
                _count_rows()
        with ThreadPoolExecutor() as pool:
            reader = pool.submit(_count_rows)
            _assert_waiting(reader)
            other.communicate()                   # closes its input, so it exits
            assert reader.result(timeout=5) == 0
    finally:
        other.kill()
        other.wait()


def test_a_warehouse_from_an_older_version_is_explained(small_warehouse, caplog):
    """Regression: after an update, a missing column was a bare error 500."""
    from api.main import app

    with duckdb.connect(str(small_warehouse)) as con:
        con.execute("create table experiment_metrics (experiment_id varchar)")
        con.execute("create table int_late_arrivals (experiment_id varchar, variant varchar)")
    client = TestClient(app)
    for missing in ("/health/late/exp_001", "/results/exp_001"):       # a column, a table
        response = client.get(missing)
        assert response.status_code == 503
        assert "make dbt-build" in response.json()["detail"]
        assert f"{missing}: " in caplog.text        # with what DuckDB said


def test_models_that_lack_a_new_column_are_explained_too(warehouse_copy):
    from api.main import app

    with duckdb.connect(str(warehouse_copy)) as con:
        con.execute("alter table experiment_metrics drop column session_seconds")
    response = TestClient(app).get("/results/exp_001")
    assert response.status_code == 503 and "make dbt-build" in response.json()["detail"]


def test_writing_adds_what_an_older_warehouse_lacks(small_warehouse):
    with duckdb.connect(str(small_warehouse)) as con:
        con.execute("create schema raw; create table raw.events (event_id varchar, revenue double)")
        con.execute("insert into raw.events values ('old', 5)")
    new = pd.DataFrame({"event_id": ["new"], "load_time_ms": [800.0], "revenue": [None]})
    with db.write_conn() as con:
        insert(con, "events", new)
    with db.read_conn() as con:
        rows = con.execute("select event_id, revenue, load_time_ms from raw.events order by 1").fetchall()
    assert rows == [("new", None, 800.0), ("old", 5.0, None)]


def test_experiments_from_before_there_were_rules_are_open_to_everybody(warehouse_copy):
    from api.main import app

    client = TestClient(app)
    before = client.get("/experiments/exp_001").json(), client.get(
        "/registry/experiments/exp_001/versions").json()
    with duckdb.connect(str(warehouse_copy)) as con:
        for table in ("experiments", "experiment_versions"):
            con.execute(f"alter table raw.{table} drop column targeting")
    assert client.get("/experiments").status_code == 503
    with db.exclusive(warehouse_copy):
        pass                                            # what `make dbt-build` does first
    assert before == (client.get("/experiments/exp_001").json(), client.get(
        "/registry/experiments/exp_001/versions").json())
    assert set(before[0]["targeting"].values()) == {None}


def test_a_warehouse_from_before_page_loads_were_recorded_keeps_working(warehouse_copy, tmp_path):
    """Building adds what the raw layer lacks. Old events then have no load times, which
    the readout says, and everything else stays as it was."""
    before = analysis.analyze_experiment()
    with duckdb.connect(str(warehouse_copy)) as con:
        for column in ("load_time_ms", "is_error", "loaded_at"):
            con.execute(f"alter table raw.events drop column {column}")
        con.execute("alter table raw.assignments drop column loaded_at")
        con.execute("drop table raw.last_build")
        con.execute("drop table stg_events")
        con.execute("create view stg_events as from raw.events")        # which is what it used to be
    run_dbt_build(warehouse_copy, work_dir=tmp_path)

    after = analysis.analyze_experiment()
    unknown = ["error_rate", "load_time_p50", "load_time_p95"]
    assert before.without_data == [] and [m.name for m in after.without_data] == unknown
    for m in after.metrics:
        assert m.test.p_value == pytest.approx(before.metric(m.metric.name).test.p_value)
    [guardrails] = [c for c in after.decision.checks if c.name == "guardrails"]
    assert "Error rate and load time (p95) can't be checked" in guardrails.detail
    assert analysis.sequential_readout().days[-1].estimate == pytest.approx(before.primary.test.estimate)


def test_a_missing_warehouse_is_reported_and_not_created(tmp_path, monkeypatch):
    from api.main import app

    path = tmp_path / "none.duckdb"
    monkeypatch.setattr(db, "DUCKDB_PATH", path)
    client = TestClient(app)
    assert client.get("/health").json()["warehouse_ready"] is False
    for response in (
        client.get("/experiments"),
        client.post("/experiments", json={"experiment_id": "x", "name": "T"}),
    ):
        assert response.status_code == 503
        assert "make demo" in response.json()["detail"]
    assert not path.exists()
