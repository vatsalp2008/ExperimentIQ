"""The plan reader: the same steps from every DuckDB version, without the clutter."""
import duckdb
import pytest

import query_plan
from config import DUCKDB_PATH
from query_plan import PlanStep, QueryPlan


@pytest.fixture
def con(warehouse):
    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)
    yield con
    con.close()


def test_a_real_query(con):
    plan = query_plan.explain(
        con, "select variant, sum(revenue) from experiment_metrics "
             "where sessions > 2 group by variant order by variant",
    )
    sort, group, scan = plan.steps
    assert [(s.depth, s.name) for s in plan.steps] \
        == [(0, "ORDER_BY"), (1, "HASH_GROUP_BY"), (2, "SEQ_SCAN")]
    assert group.detail == "sum(revenue) by variant"       # DuckDB itself says sum(#1), #0
    assert sort.detail.endswith("variant ASC") and not sort.detail.startswith("by")
    assert scan.detail.startswith("experiment_metrics, ") and "sessions" in scan.detail
    n_all, n_kept = con.execute(
        "select count(*), count(*) filter (where sessions > 2) from experiment_metrics"
    ).fetchone()
    assert (scan.rows_read, scan.rows, group.rows, sort.rows) == (n_all, n_kept, 2, 2)
    assert group.rows_read is None
    assert plan.total_ms > 0 and all(s.ms >= 0 for s in plan.steps)


def test_a_statement_without_a_plan_is_an_error(con):
    with pytest.raises(ValueError, match="no plan"):
        query_plan.explain(con, "values (1)")


def _version_1(name, info, children=(), *, ms=0.0, rows=2, read=0):
    return {
        "operator_name": name, "operator_type": name, "extra_info": info,
        "operator_timing": ms / 1000, "operator_cardinality": rows,
        "operator_rows_scanned": read, "children": list(children),
    }


def _version_2(name, info, children=(), *, ms=0.0, rows=2, read=0):
    step = {
        "name": name, "type": name, "extra_info": info,
        "timing": ms / 1000, "intermediate_rows": rows,
    }
    return step | ({"rows_scanned": read} if read else {}) \
        | ({"children": list(children)} if children else {})


def _report(version, *, projection_ms=0.5):
    """One query as each version reports it, with the steps DuckDB adds on its own."""
    step = _version_1 if version == 1 else _version_2
    scan = step("SEQ_SCAN", {
        "Table": "shop.main.experiment_metrics", "Projections": ["variant", "revenue"],
        "Filters": ["sessions>2", "optional: Dynamic Filter (variant)"],
    }, ms=30, rows=500, read=900)
    computed = step("PROJECTION", {"Projections": ["variant", "(revenue * 2)"]}, [scan],
                    ms=projection_ms, rows=500)
    packed = step("PROJECTION", {"Projections": [
        "__internal_compress_string_uhugeint(#0)", "#1"]}, [computed], rows=500)
    group = step("HASH_GROUP_BY", {"Groups": "#0", "Aggregates": ["count_star()", "avg(#1)"]},
                 [packed], ms=60)
    unpacked = step("PROJECTION", {"Projections": [
        "__internal_decompress_string(#0)", "#1", "#2"]}, [group])
    top = step("TOP_N", {"Top": "1", "Order By": "shop.main.experiment_metrics.variant ASC"},
               [unpacked], ms=10, rows=1)
    wrapped = step("EXPLAIN_ANALYZE", {}, [top], rows=0)
    if version == 1:
        return {"latency": 0.02, "children": [wrapped]}
    return {"query": {"total_time": 0.02},
            "operator": [step("RESULT_COLLECTOR", {}, [wrapped], rows=0)]}


@pytest.mark.parametrize("version", [1, 2])
def test_both_report_formats_give_the_same_plan(version):
    assert query_plan._read(_report(version), "shop") == QueryPlan(20, [
        PlanStep(0, "TOP_N", "first 1 by experiment_metrics.variant ASC", 1, None, 10),
        PlanStep(1, "HASH_GROUP_BY", "count_star(), avg((revenue * 2)) by variant", 2, None, 60),
        PlanStep(2, "SEQ_SCAN", "experiment_metrics, sessions>2", 500, 900, 30),
    ])


@pytest.mark.parametrize("version", [1, 2])
def test_a_projection_that_takes_time_is_shown(version):
    plan = query_plan._read(_report(version, projection_ms=100), "shop")
    assert [(s.depth, s.name) for s in plan.steps] \
        == [(0, "TOP_N"), (1, "HASH_GROUP_BY"), (2, "PROJECTION"), (3, "SEQ_SCAN")]
    assert plan.steps[2].detail == "variant, (revenue * 2)"


def test_only_column_numbers_are_replaced():
    named = query_plan._with_names("""sum(#1) FILTER (page = '#1' OR "#1" > #7)""", ["a", "b"])
    assert named == """sum(b) FILTER (page = '#1' OR "#1" > #7)"""
