"""What DuckDB did to answer a query: every step, its rows and its time.

``EXPLAIN ANALYZE`` runs the query and reports on it as JSON. This module is the
only reader of that report, because its layout depends on the DuckDB version and
because most of its steps just move columns around.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass

import duckdb

_NO_PLAN = "DuckDB has no plan for this statement"
# DuckDB's own wrapping around the query.
_WRAPPERS = {"RESULT_COLLECTOR", "EXPLAIN_ANALYZE"}
# A projection picks, renames or computes columns. Plans are full of them, so one
# that takes less than this share of the time is left out.
_NOISE = 0.05


@dataclass
class PlanStep:
    depth: int              # a step works on the rows of the deeper steps below it
    name: str               # DuckDB's name for it, such as HASH_JOIN
    detail: str
    rows: int               # rows it handed on
    rows_read: int | None   # only for scans: rows it had to look at
    ms: float               # added up over all threads


@dataclass
class QueryPlan:
    total_ms: float         # how long the query took
    steps: list[PlanStep]   # the last step first, as DuckDB prints it


def explain(con: duckdb.DuckDBPyConnection, sql: str) -> QueryPlan:
    """Run ``sql`` and say how. Raises ValueError if DuckDB does not plan it."""
    rows = con.execute(f"explain (analyze, format json) {sql}").fetchall()
    if not rows:
        raise ValueError(_NO_PLAN)
    catalog = con.execute("select current_catalog()").fetchone()[0]
    return _read(json.loads(rows[0][1]), catalog)


def _read(report: dict, catalog: str) -> QueryPlan:
    if "operator" in report:        # DuckDB 2
        seconds, roots = report["query"]["total_time"], report["operator"]
    elif "children" in report:      # DuckDB 1
        seconds, roots = report["latency"], [_as_version_2(s) for s in report["children"]]
    else:
        raise ValueError(_NO_PLAN)

    noise_ms = _NOISE * sum(_total_ms(root) for root in roots)
    return QueryPlan(
        total_ms=seconds * 1000,
        steps=[step for root in roots for step in _steps(root, 0, noise_ms, catalog)],
    )


def _as_version_2(step: dict) -> dict:
    return {
        "name": step["operator_name"],
        "extra_info": step["extra_info"],
        "intermediate_rows": step["operator_cardinality"],
        "rows_scanned": step["operator_rows_scanned"],
        "timing": step["operator_timing"],
        "children": [_as_version_2(child) for child in step["children"]],
    }


def _total_ms(step: dict) -> float:
    return step["timing"] * 1000 + sum(_total_ms(child) for child in step.get("children", []))


def _steps(step: dict, depth: int, noise_ms: float, catalog: str) -> Iterator[PlanStep]:
    name, ms = step["name"], step["timing"] * 1000
    if name not in _WRAPPERS and not (name == "PROJECTION" and ms <= noise_ms):
        yield PlanStep(
            depth=depth, name=name, detail=_detail(step, catalog),
            rows=step["intermediate_rows"], rows_read=step.get("rows_scanned") or None, ms=ms,
        )
        depth += 1
    for child in step.get("children", []):
        yield from _steps(child, depth, noise_ms, catalog)


def _detail(step: dict, catalog: str) -> str:
    """What the step works on, in one line."""
    info, columns = step["extra_info"], _columns(step.get("children", []))
    parts = [*_texts(info, "Table"), *_texts(info, "Function"), *_texts(info, "CTE Name")]
    if info.get("Join Type", "INNER") != "INNER":
        parts.append(info["Join Type"])
    keys = ["Conditions", "Filters", "Expression", "Aggregates"]
    if step["name"] in ("PROJECTION", "WINDOW"):    # for a scan: merely the columns it reads
        keys.append("Projections")
    for key in keys:
        # An optional filter is a hint that lets a scan skip blocks. It removes no rows.
        parts += [t for t in _texts(info, key) if not t.startswith("optional:")]
    if "Top" in info:
        parts.append(f"first {info['Top']}")
    by = _texts(info, "Groups") + _texts(info, "Order By")
    text = " by ".join(", ".join(filter(None, texts)) for texts in (parts, by) if any(texts))
    text = re.sub(rf"\b{re.escape(catalog)}\.(main\.)?", "", text)
    return _with_names(text, columns)


def _texts(info: dict, key: str) -> list[str]:
    value = info.get(key, [])       # DuckDB writes a list of one as a plain string
    return value if isinstance(value, list) else [value]


def _columns(children: list[dict]) -> list[str]:
    """What is in each column a step receives, as far as a projection says so."""
    if len(children) != 1 or children[0]["name"] != "PROJECTION":
        return []
    projection = children[0]
    below = _columns(projection["children"])
    return [_with_names(t, below) for t in _texts(projection["extra_info"], "Projections")]


def _with_names(text: str, columns: list[str]) -> str:
    """``avg(#1)`` means the second column of the step below. Since that step is
    usually left out, say ``avg(revenue)``. Anything in quotes stays as it is."""
    text = re.sub(r"__internal_\w+\((#\d+)[^()]*\)", r"\1", text)   # only packs a value tighter
    return re.sub(
        r"""'[^']*'|"[^"]*"|#(\d+)""",
        lambda m: columns[int(m[1])] if m[1] and int(m[1]) < len(columns) else m[0],
        text,
    )
