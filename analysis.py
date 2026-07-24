"""Experiment analysis orchestration.

Pulls the dbt marts out of DuckDB and runs the statistical engine end-to-end,
returning a structured result. Kept separate from the CLI so the future FastAPI
layer can reuse it unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import duckdb
import pandas as pd

from config import DEMO_EXPERIMENT_ID, DUCKDB_PATH
from stats_engine import cuped, hypothesis, novelty, sequential, srm
from stats_engine.multiple_testing import benjamini_hochberg


def get_connection(read_only: bool = True) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(DUCKDB_PATH), read_only=read_only)


@dataclass
class AnalysisResult:
    experiment_id: str
    srm: srm.SRMResult
    n_control: int
    n_treatment: int
    revenue_welch: hypothesis.TestResult
    revenue_cuped: cuped.CUPEDResult
    revenue_welch_cuped: hypothesis.TestResult
    purchase_rate_delta: hypothesis.TestResult
    ctr_delta: hypothesis.TestResult
    always_valid_p: float
    obf_boundary: sequential.Boundary
    novelty: novelty.NoveltyResult | None
    corrected: dict[str, Any]


def analyze_experiment(experiment_id: str = DEMO_EXPERIMENT_ID) -> AnalysisResult:
    con = get_connection()
    try:
        m = con.execute(
            "select * from experiment_metrics where experiment_id = ?",
            [experiment_id],
        ).df()
        ts = con.execute(
            "select variant, event_date, conversion_rate "
            "from metric_timeseries where experiment_id = ? order by event_date",
            [experiment_id],
        ).df()
    finally:
        con.close()

    if m.empty:
        raise ValueError(f"no metrics found for experiment '{experiment_id}'")

    control = m[m.variant == "control"]
    treatment = m[m.variant == "treatment"]

    # --- SRM hard block ------------------------------------------------------
    srm_res = srm.check(len(control), len(treatment), expected_split=0.5)

    # --- Primary continuous metric: revenue (Welch + CUPED) ------------------
    welch = hypothesis.t_test(control.revenue.to_numpy(), treatment.revenue.to_numpy())
    cuped_res = cuped.apply(
        control.revenue.to_numpy(), control.pre_exp_revenue.to_numpy(),
        treatment.revenue.to_numpy(), treatment.pre_exp_revenue.to_numpy(),
    )
    welch_cuped = hypothesis.t_test(
        cuped_res.adjusted_control, cuped_res.adjusted_treatment
    )

    # --- Ratio metrics via the delta method ----------------------------------
    purchase_rate_delta = hypothesis.delta_method_ratio(
        control.purchases.to_numpy(), control.sessions.to_numpy(),
        treatment.purchases.to_numpy(), treatment.sessions.to_numpy(),
    )
    ctr_delta = hypothesis.delta_method_ratio(
        control.clicks.to_numpy(), control.pageviews.to_numpy(),
        treatment.clicks.to_numpy(), treatment.pageviews.to_numpy(),
    )

    # --- Sequential testing ---------------------------------------------------
    avp = sequential.always_valid_pvalue(
        control.revenue.to_numpy(), treatment.revenue.to_numpy()
    )
    obf = sequential.obrien_fleming_boundary(n_looks=5, alpha=0.05)

    # --- Novelty --------------------------------------------------------------
    novelty_res = None
    if not ts.empty:
        try:
            novelty_res = novelty.analyze(ts, metric="conversion_rate")
        except ValueError:
            novelty_res = None

    # --- Multiple-testing correction across the reported metrics --------------
    metric_ps = {
        "revenue (CUPED)": welch_cuped.p_value,
        "purchase_rate": purchase_rate_delta.p_value,
        "ctr": ctr_delta.p_value,
    }
    bh = benjamini_hochberg(list(metric_ps.values()))
    corrected = {
        name: {"p_value": p, "reject": rej}
        for (name, p), rej in zip(metric_ps.items(), bh.reject)
    }

    return AnalysisResult(
        experiment_id=experiment_id,
        srm=srm_res,
        n_control=len(control),
        n_treatment=len(treatment),
        revenue_welch=welch,
        revenue_cuped=cuped_res,
        revenue_welch_cuped=welch_cuped,
        purchase_rate_delta=purchase_rate_delta,
        ctr_delta=ctr_delta,
        always_valid_p=avp,
        obf_boundary=obf,
        novelty=novelty_res,
        corrected=corrected,
    )
