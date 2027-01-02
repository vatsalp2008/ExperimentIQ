"""Experiment analysis orchestration.

Pulls the dbt marts out of DuckDB and runs the statistical engine end-to-end,
returning a structured result. Shared by the CLI and the API, so the two can never
disagree.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from config import DEFAULT_MIN_EFFECT, DEMO_EXPERIMENT_ID
from db import read_conn
from stats_engine import (
    bayesian, decision, interference, metrics, novelty, power, sequential, srm,
)
from stats_engine.causal import did, psm, synthetic_control


class NotAnalysable(ValueError):
    """This experiment has no readout. The message says why."""


class NoEvents(NotAnalysable):
    """Users may already be assigned, but nothing they did is in the models."""

    def __init__(self, experiment_id: str) -> None:
        super().__init__(
            f"the models have no events for experiment '{experiment_id}' yet "
            "(after loading some, run `make dbt-build`)"
        )


@dataclass(frozen=True)
class ExperimentConfig:
    """The parts of an experiment's definition that the analysis depends on."""
    primary_metric: str
    guardrail_metrics: list[str]
    traffic_split: float
    min_effect: float
    start_date: datetime | None = None
    end_date: datetime | None = None


def load_config(con: duckdb.DuckDBPyConnection, experiment_id: str) -> ExperimentConfig:
    row = con.execute(
        "select primary_metric, guardrail_metrics, traffic_split, min_effect, "
        "start_date, end_date from raw.experiments where experiment_id = ?",
        [experiment_id],
    ).fetchone()
    if row is None:
        raise NotAnalysable(f"unknown experiment '{experiment_id}'")
    primary, guardrails, split, min_effect, start, end = row
    return ExperimentConfig(
        primary_metric=primary,
        guardrail_metrics=list(guardrails or []),
        traffic_split=split,
        min_effect=min_effect if min_effect is not None else DEFAULT_MIN_EFFECT,
        start_date=start,
        end_date=end,
    )


@dataclass
class AnalysisResult:
    experiment_id: str
    n_control: int
    n_treatment: int
    srm: srm.SRMResult
    metrics: list[metrics.MetricResult]    # primary, then guardrails, then the rest
    without_data: list[metrics.Metric]     # the metrics that are not among them
    always_valid_p: float                  # primary metric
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
    with read_conn() as con:
        config = load_config(con, experiment_id)
        primary_metric = metrics.get(config.primary_metric)
        # Every column name comes from the metric catalog, never from user input.
        m = con.execute(
            f"select variant, {', '.join(metrics.USER_COLUMNS)} "
            "from experiment_metrics where experiment_id = ?",
            [experiment_id],
        ).df()
        ts = con.execute(
            f"select variant, event_date, {primary_metric.name} "
            "from metric_timeseries where experiment_id = ? order by event_date",
            [experiment_id],
        ).df()

    if m.empty:
        raise NoEvents(experiment_id)

    control = m[m.variant == "control"]
    treatment = m[m.variant == "treatment"]
    if min(len(control), len(treatment)) < 2:
        raise NotAnalysable(
            f"experiment '{experiment_id}' needs at least two users in each group"
        )

    srm_res = srm.check(
        len(control), len(treatment), expected_split=config.traffic_split
    )
    try:
        results = metrics.evaluate(
            control, treatment, config.primary_metric, config.guardrail_metrics
        )
    except metrics.NotMeasurable as e:
        raise NotAnalysable(f"the primary metric has no usable data ({e})") from e
    primary = results[0]
    measured = {r.metric.name for r in results}
    without_data = [m for m in metrics.CATALOG.values() if m.name not in measured]

    try:
        novelty_res = novelty.analyze(
            ts, metric=primary_metric.name, lower_is_better=primary_metric.lower_is_better
        )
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
        without_data=without_data,
        always_valid_p=sequential.always_valid_pvalue(*primary.values),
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
            guardrails_without_data=[
                m for m in without_data if m.name in config.guardrail_metrics
            ],
            min_effect=config.min_effect,
            power=power_res,
            novelty=novelty_res,
        ),
    )


@dataclass(frozen=True)
class DayReading:
    """What the experiment showed at the end of one day, using all data up to then."""
    day: int                      # 1 = the first day
    date: date
    n_users: int
    estimate: float
    ci_lower: float
    ci_upper: float
    p_value: float                # valid only if this was the planned last day
    always_valid_p: float         # valid on every day


@dataclass(frozen=True)
class SequentialReadout:
    """The primary metric day by day: when could the experiment have been stopped?"""
    metric: metrics.Metric
    alpha: float
    days: list[DayReading]
    looks: list[sequential.Look]

    @property
    def peeking_stop(self) -> int | None:
        """First day a daily check for ``p < alpha`` would have stopped. Not valid."""
        return next((d.day for d in self.days if d.p_value < self.alpha), None)

    @property
    def planned_stop(self) -> int | None:
        """First planned look that crossed its O'Brien-Fleming bound."""
        return next((look.day for look in self.looks if look.crossed), None)

    @property
    def always_valid_stop(self) -> int | None:
        """First day the always-valid p-value was below ``alpha``."""
        return next((d.day for d in self.days if d.always_valid_p < self.alpha), None)


def _added_up(column: str) -> str:
    """SQL that turns a user's days into a column of the experiment_metrics mart."""
    if column == "converted":
        return "max(case when u.purchases > 0 then 1 else 0 end)"
    if column == "load_times":
        return "flatten(list(u.load_times))"
    return f"sum(u.{column})"


def sequential_readout(experiment_id: str = DEMO_EXPERIMENT_ID) -> SequentialReadout:
    """Repeat the primary metric's test after every day of the experiment.

    Each day uses every user's totals so far, so the last day is the same test as the
    one in :func:`analyze_experiment`.
    """
    with read_conn() as con:
        config = load_config(con, experiment_id)
        metric = metrics.get(config.primary_metric)
        # Every column name comes from the metric catalog, never from user input.
        needed = [c for c in (metric.numerator, metric.denominator) if c]
        totals = con.execute(
            f"""
            select
                upto.event_date,
                u.variant,
                {", ".join(f"{_added_up(c)} as {c}" for c in needed)},
                any_value(m.pre_exp_revenue) as pre_exp_revenue
            from int_user_daily u
            join experiment_metrics m using (experiment_id, user_id)
            join (
                select distinct event_date from int_user_daily where experiment_id = $id
            ) upto on u.event_date <= upto.event_date
            where u.experiment_id = $id
            group by upto.event_date, u.variant, u.user_id
            """,
            {"id": experiment_id},
        ).df()
    if totals.empty:
        raise NoEvents(experiment_id)

    start = pd.Timestamp(config.start_date or totals.event_date.min()).normalize()
    days = []
    for as_of, users in totals.groupby("event_date"):
        control, treatment = (users[users.variant == v] for v in ("control", "treatment"))
        if min(len(control), len(treatment)) < 2:
            continue
        try:
            result = metrics.measure(metric, "primary", control, treatment)
        except metrics.NotMeasurable:            # for example, nobody has bought yet
            continue
        days.append(DayReading(
            day=(as_of - start).days + 1, date=as_of.date(), n_users=len(users),
            estimate=result.test.estimate, ci_lower=result.test.ci_lower,
            ci_upper=result.test.ci_upper, p_value=result.test.p_value,
            always_valid_p=sequential.always_valid_pvalue(*result.values),
        ))

    alpha = 0.05
    end = config.end_date or totals.event_date.max() + pd.Timedelta(days=1)
    return SequentialReadout(
        metric=metric, alpha=alpha, days=days,
        looks=sequential.planned_looks(
            {d.day: d.p_value for d in days}, max((end - start).days, 1), alpha=alpha
        ),
    )


@dataclass
class CausalDemoResult:
    did: dict[str, Any]               # the experiment's own revenue
    did_scenario: dict[str, Any]
    psm: dict[str, Any]
    synthetic_control: dict[str, Any]


def _did_scenario() -> dict[str, Any]:
    """Labeled scenario: a change launched in one of two regions; weekly sales per
    store, with a known effect.

    One region always sold more and both are growing. So "after against before" counts
    the growth as an effect, and "this region against the other" counts the old
    difference. DiD removes both."""
    rng = np.random.default_rng(0)
    stores, launch, true_effect = 120, 9, 5.0       # per region; launched in week 9
    weeks = np.arange(1, 17)
    treated = np.repeat([0, 1], stores)
    shared = 0.6 * weeks + 2.0 * np.sin(2 * np.pi * weeks / 8)
    noise = rng.normal(0, 4, (len(treated), len(weeks)))
    for w in range(1, len(weeks)):                  # a good week is often followed by another
        noise[:, w] = 0.5 * noise[:, w - 1] + np.sqrt(0.75) * noise[:, w]
    sales = 50 + 8 * treated[:, None] + rng.normal(0, 6, len(treated))[:, None] + shared + noise
    sales[:, weeks >= launch] += true_effect * treated[:, None]

    panel = pd.DataFrame({
        "sales": sales.ravel(),
        "store": np.repeat(np.arange(len(treated)), len(weeks)),
        "week": np.tile(weeks, len(treated)),
        "treated": np.repeat(treated, len(weeks)),
    })
    panel["post"] = (panel.week >= launch).astype(int)
    res = did.difference_in_differences(panel, "sales", time_col="week", unit_col="store")
    mean = panel.groupby(["treated", "post"]).sales.mean()
    return {
        "true_effect": true_effect, "launch_week": launch, "n_stores": stores,
        "att": res.att, "ci_lower": res.ci_lower, "ci_upper": res.ci_upper,
        "p_value": res.p_value, "parallel_trends_p": res.parallel_trends_p,
        "after_vs_before": float(mean[1, 1] - mean[1, 0]),
        "region_vs_region": float(mean[1, 1] - mean[0, 1]),
        "weeks": [vars(g) for g in did.gap_by_period(panel, "sales", "store", "week")],
    }


def _synthetic_control_demo() -> dict[str, Any]:
    """Labeled scenario: one treated market vs. donor markets over 24 weeks,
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
    """Two labeled scenarios: (1) cluster-randomized data with a NULL effect,
    showing an instance where the naive individual-level test falsely rejects but
    the correct cluster-level test does not; (2) spillover from treated peers
    contaminating control users."""
    # (1) Cluster randomization under the null. Scan seeds for an illustrative
    # instance of the naive test's inflated false-positive behavior.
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
    """DiD on the real warehouse (pre vs. in-experiment revenue) + labeled synthetic
    scenarios for DiD over time, PSM and synthetic control. Shared by the CLI and the
    API so they never diverge.
    """
    with read_conn() as con:
        m = con.execute(
            "select user_id, variant, pre_exp_revenue, revenue from experiment_metrics "
            "where experiment_id = ?",
            [experiment_id],
        ).df()
    if m.empty:
        raise NoEvents(experiment_id)

    # --- DiD: pre-period = pre_exp_revenue, post = in-experiment revenue. -----
    treated = (m.variant == "treatment").astype(int)
    long = pd.concat(
        [
            pd.DataFrame({"user": m.user_id, "y": m.pre_exp_revenue, "treated": treated, "post": 0}),
            pd.DataFrame({"user": m.user_id, "y": m.revenue, "treated": treated, "post": 1}),
        ],
        ignore_index=True,
    )
    did_res = did.difference_in_differences(long, outcome="y", unit_col="user")

    # --- PSM: people chose for themselves whether to use a feature. Simulated, so the true
    # effect on what they spend is known.
    rng = np.random.default_rng(0)
    n = 5000
    orders, visits = rng.normal(0, 1, n), rng.normal(0, 1, n)
    t = (rng.random(n) < 1 / (1 + np.exp(-(0.8 * orders + 0.5 * visits)))).astype(int)
    true_effect = 8.0
    y = 2.0 * orders + 1.0 * visits + true_effect * t + rng.normal(0, 3, n)
    obs = pd.DataFrame({"treated": t, "past orders": orders, "past visits": visits, "y": y})
    naive = float(y[t == 1].mean() - y[t == 0].mean())
    psm_res = psm.propensity_score_matching(obs, "treated", ["past orders", "past visits"], "y")

    return CausalDemoResult(
        did={
            "att": did_res.att, "ci_lower": did_res.ci_lower,
            "ci_upper": did_res.ci_upper, "p_value": did_res.p_value, "n": did_res.n,
        },
        did_scenario=_did_scenario(),
        psm={
            "true_effect": true_effect, "naive_estimate": naive,
            "att": psm_res.att, "ci_lower": psm_res.ci_lower, "ci_upper": psm_res.ci_upper,
            "n_treated": psm_res.n_treated,
            "smd_before": psm_res.smd_before, "smd_after": psm_res.smd_after,
        },
        synthetic_control=_synthetic_control_demo(),
    )
