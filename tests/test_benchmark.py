"""The benchmark is only meaningful if both queries answer the same question."""
import duckdb
import pytest

import benchmark
from config import DEMO_EXPERIMENT_ID, DUCKDB_PATH


@pytest.fixture
def con(warehouse):
    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)
    yield con
    con.close()


def test_both_queries_return_the_same_rows(con):
    """Regression: the raw query averaged per purchase, the mart query per user."""
    res = benchmark.run(con, DEMO_EXPERIMENT_ID, runs=1)
    assert res.rows_match
    assert res.n_events > 0
    assert res.speedup == pytest.approx(res.raw_ms / res.mart_ms)


def test_a_mismatch_is_reported_not_hidden(con, monkeypatch):
    per_purchase = benchmark.RAW_SQL.replace("group by a.variant, e.user_id", "group by all")
    monkeypatch.setattr(
        benchmark, "RAW_SQL", per_purchase.replace("e.user_id,", "e.event_id as user_id,")
    )
    assert not benchmark.run(con, DEMO_EXPERIMENT_ID, runs=1).rows_match


def test_the_queries_it_hands_out_run_as_they_are(con):
    res = benchmark.run(con, DEMO_EXPERIMENT_ID, runs=1)
    raw, mart = (con.execute(sql).fetchall() for sql in (res.raw_sql, res.mart_sql))
    assert raw and benchmark._same_rows(raw, mart)


def test_unknown_experiment_is_an_error(con):
    with pytest.raises(ValueError):
        benchmark.run(con, "nope", runs=1)
