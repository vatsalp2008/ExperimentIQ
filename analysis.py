"""Experiment analysis orchestration.

Pulls the dbt marts out of DuckDB and runs the statistical engine end-to-end,
returning a structured result. Kept separate from the CLI so the future FastAPI
layer can reuse it unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from config import DEFAULT_MIN_EFFECT, DEMO_EXPERIMENT_ID, DUCKDB_PATH
from stats_engine import (
    bayesian, decision, interference, metrics, novelty, power, sequential, srm,
)
from stats_engine.causal import did, psm, synthetic_control


def get_connection(read_only: bool = True) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(DUCKDB_PATH), read_only=read_only)


@dataclass(frozen=True)
class ExperimentConfig:
    """The parts of an experiment's definition that the analysis depends on."""
    primary_metric: str
    guardrail_metrics: list[str]
    traffic_split: float
    min_effect: float


def load_config(con: duckdb.DuckDBPyConnection, experiment_id: str) -> ExperimentConfig:
    row = con.execute(
        "select primary_metric, guardrail_metrics, traffic_split, min_effect "
        "from raw.experiments where experiment_id = ?",
        [experiment_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"unknown experiment '{experiment_id}'")
    primary, guardrails, split, min_effect = row
    return ExperimentConfig(
        primary_metric=primary,
        guardrail_metrics=list(guardrails or []),
        traffic_split=split,
        min_effect=min_effect if min_effect is not None else DEFAULT_MIN_EFFECT,
    )


@dataclass
class AnalysisResult:
    experiment_id: str
    n_control: int
    n_treatment: int
    srm: srm.SRMResult
    metrics: list[metrics.MetricResult]    # primary, then guardrails, then the rest
    always_valid_p: float                  # primary metric
    obf_boundary: sequential.Boundary
    novelty: novelty.NoveltyResult | None  # primary metric
    bayesian: bayesian.BayesianResult
    power: power.EffectPower | None        # primary metric
    decision: decision.Decision

    @property
    def primary(self) -> metrics.MetricResult:
        return self.metrics[0]

    def metric(self, name: str) -> metrics.MetricResult:
        return next(m for m in self.metrics if m.metric.name == name)


def analyze_experiment(experiment_id: str = DEMO_EXPERIMENT_ID) -> AnalysisResult:
    con = get_connection()
    try:
        config = load_config(con, experiment_id)
        primary_metric = metrics.get(config.primary_metric)
        m = con.execute(
            "select * from experiment_metrics where experiment_id = ?",
            [experiment_id],
        ).df()
        # The column name comes from the metric catalog, never from user input.
        ts = con.execute(
            f"select variant, event_date, {primary_metric.name} "
            "from metric_timeseries where experiment_id = ? order by event_date",
            [experiment_id],
        ).df()
    finally:
        con.close()

    if m.empty:
        raise ValueError(f"no metrics found for experiment '{experiment_id}'")

    control = m[m.variant == "control"]
    treatment = m[m.variant == "treatment"]
    if min(len(control), len(treatment)) < 2:
        raise ValueError(
            f"experiment '{experiment_id}' needs at least two users in each group"
        )

    srm_res = srm.check(
        len(control), len(treatment), expected_split=config.traffic_split
    )
    results = metrics.evaluate(
        control, treatment, config.primary_metric, config.guardrail_metrics
    )
    primary = results[0]

    try:
        novelty_res = novelty.analyze(ts, metric=primary_metric.name)
    except ValueError:                     # no day has users in both groups
        novelty_res = None

    power_res = None
    if primary.baseline > 0 and primary.test.std_err > 0:
        power_res = power.power_to_detect(
            config.min_effect * primary.baseline, primary.test.std_err, current_n=len(m)
        )

    return AnalysisResult(
        experiment_id=experiment_id,
        n_control=len(control),
        n_treatment=len(treatment),
        srm=srm_res,
        metrics=results,
        always_valid_p=sequential.always_valid_pvalue(*primary.values),
        obf_boundary=sequential.obrien_fleming_boundary(n_looks=5, alpha=0.05),
        novelty=novelty_res,
        bayesian=bayesian.beta_binomial(
            control_successes=int(control.converted.sum()), control_n=len(control),
            treatment_successes=int(treatment.converted.sum()), treatment_n=len(treatment),
        ),
        power=power_res,
        decision=decision.decide(
            srm=srm_res,
            primary=primary,
            guardrails=[r for r in results if r.role == "guardrail"],
            min_effect=config.min_effect,
            power=power_res,
            novelty=novelty_res,
        ),
    )


@dataclass
class CausalDemoResult:
    did: dict[str, Any]
    psm: dict[str, Any]
    synthetic_control: dict[str, Any]


def _synthetic_control_demo() -> dict[str, Any]:
    """Labelled scenario: one treated market vs. donor markets over 24 weeks,
    with a known intervention effect at week 16. Shows SC building a bespoke
    control whose pre-period tracks the treated market, then measuring the gap."""
    rng = np.random.default_rng(7)
    T, start, n_donors = 24, 16, 6
    weeks = np.arange(T)
    seasonal = 3.0 * np.sin(2 * np.pi * weeks / 6)
    donors = np.column_stack([
        np.cumsum(rng.normal(rng.uniform(-0.1, 0.3), 1.0, T)) + 60 + seasonal
        for _ in range(n_donors)
    ])
    # Treated market is mostly donors 0 and 4.
    w_true = np.zeros(n_donors); w_true[0] = 0.55; w_true[4] = 0.45
    treated = donors @ w_true + rng.normal(0, 0.4, T)
    true_effect = 7.0
    treated[start:] += true_effect

    res = synthetic_control.fit(treated, donors, treatment_start=start)
    return {
        "weeks": weeks.tolist(),
        "treated": res.treated,
        "synthetic": res.synthetic,
        "treatment_start": res.treatment_start,
        "att": res.att,
        "pre_rmse": res.pre_rmse,
        "true_effect": true_effect,
        "weights": res.weights,
    }


@dataclass
class InterferenceDemoResult:
    cluster: dict[str, Any]
    spillover: dict[str, Any]


def run_interference_demo() -> InterferenceDemoResult:
    """Two labelled scenarios: (1) cluster-randomized data with a NULL effect,
    showing an instance where the naive individual-level test falsely rejects but
    the correct cluster-level test does not; (2) spillover from treated peers
    contaminating control users."""
    # (1) Cluster randomization under the null. Scan seeds for an illustrative
    # instance of the naive test's inflated false-positive behaviour.
    def make(seed: int, effect: float = 0.0, k: int = 40, m: int = 40):
        rng = np.random.default_rng(seed)
        cids = np.repeat(np.arange(k), m)
        variants = np.where(np.repeat(np.arange(k) % 2 == 0, m), "treatment", "control")
        u = rng.normal(0, 1.0, k)
        y = u[cids] + rng.normal(0, 1.0, k * m)
        y += np.where(variants == "treatment", effect, 0.0)
        return y, cids, variants

    chosen = None
    for seed in range(300):
        y, cids, variants = make(seed)
        res = interference.cluster_robust_ttest(y, cids, variants)
        if res.naive_p_value < 0.05 and res.cluster_p_value > 0.05:
            chosen = res
            break
    if chosen is None:  # fallback: just use seed 0
        y, cids, variants = make(0)
        chosen = interference.cluster_robust_ttest(y, cids, variants)

    cluster = {
        "naive_p_value": chosen.naive_p_value,
        "cluster_p_value": chosen.cluster_p_value,
        "icc": chosen.icc,
        "design_effect": chosen.design_effect,
        "n_clusters": chosen.n_clusters,
        "n_units": chosen.n_units,
        "true_effect": 0.0,
    }

    # (2) Spillover: control outcome rises with the fraction of treated peers.
    rng = np.random.default_rng(11)
    n = 1500
    exposure = rng.uniform(0, 1, n)
    slope_true = 1.5
    outcome = 5 + slope_true * exposure + rng.normal(0, 1, n)
    sp = interference.detect_spillover(outcome, exposure)
    intercept = float(outcome.mean() - sp.slope * exposure.mean())
    idx = rng.choice(n, 120, replace=False)
    spillover = {
        "slope": sp.slope,
        "intercept": intercept,
        "p_value": sp.p_value,
        "is_present": sp.is_present,
        "correlation": sp.correlation,
        "true_slope": slope_true,
        "points": [{"exposure": float(exposure[i]), "outcome": float(outcome[i])} for i in idx],
    }
    return InterferenceDemoResult(cluster=cluster, spillover=spillover)


def run_causal_demo(experiment_id: str = DEMO_EXPERIMENT_ID) -> CausalDemoResult:
    """DiD on the real warehouse (pre vs. in-experiment revenue) + a labelled
    synthetic PSM scenario. Shared by the CLI and the API so they never diverge.
    """
    con = get_connection()
    try:
        m = con.execute(
            "select * from experiment_metrics where experiment_id = ?",
            [experiment_id],
        ).df()
    finally:
        con.close()
    if m.empty:
        raise ValueError(f"no metrics found for experiment '{experiment_id}'")

    # --- DiD: pre-period = pre_exp_revenue, post = in-experiment revenue. -----
    treated = (m.variant == "treatment").astype(int)
    long = pd.concat(
        [
            pd.DataFrame({"y": m.pre_exp_revenue, "treated": treated, "post": 0}),
            pd.DataFrame({"y": m.revenue, "treated": treated, "post": 1}),
        ],
        ignore_index=True,
    )
    did_res = did.difference_in_differences(long, outcome="y")

    # --- PSM: labelled synthetic observational scenario, known +8 effect. -----
    rng = np.random.default_rng(0)
    n = 5000
    x1, x2 = rng.normal(0, 1, n), rng.normal(0, 1, n)
    t = (rng.random(n) < 1 / (1 + np.exp(-(0.8 * x1 + 0.5 * x2)))).astype(int)
    true_effect = 8.0
    y = 2.0 * x1 + 1.0 * x2 + true_effect * t + rng.normal(0, 3, n)
    obs = pd.DataFrame({"treated": t, "x1": x1, "x2": x2, "y": y})
    naive = float(y[t == 1].mean() - y[t == 0].mean())
    psm_res = psm.propensity_score_matching(obs, "treated", ["x1", "x2"], "y")

    return CausalDemoResult(
        did={
            "att": did_res.att, "ci_lower": did_res.ci_lower,
            "ci_upper": did_res.ci_upper, "p_value": did_res.p_value, "n": did_res.n,
        },
        psm={
            "true_effect": true_effect, "naive_estimate": naive,
            "att": psm_res.att, "att_std_err": psm_res.att_std_err,
            "n_treated": psm_res.n_treated,
            "smd_before": psm_res.smd_before, "smd_after": psm_res.smd_after,
        },
        synthetic_control=_synthetic_control_demo(),
    )
