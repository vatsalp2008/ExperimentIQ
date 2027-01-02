"""Pydantic request/response models for the API."""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field

import analysis
from assignment_service.eligibility import Targeting
from assignment_service.models import ExperimentStatus
from config import DEFAULT_MIN_EFFECT
from experiment_data import DEFAULT_DAYS, DEFAULT_USERS
from simulator import scenarios
from stats_engine import metrics


# In these validators a ValueError becomes a 422 with the same message.
def _known_metric(name: str) -> str:
    metrics.get(name)
    return name


def _known_scenario(name: str) -> str:
    scenarios.get(name)
    return name


def _usable_id(experiment_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", experiment_id):
        raise ValueError(
            "an experiment id can have up to 64 letters, digits, dashes and underscores"
        )
    return experiment_id


# A metric the platform can actually test. Anything else would be accepted here
# and then fail when somebody asks for the results.
MetricName = Annotated[str, AfterValidator(_known_metric)]
ScenarioName = Annotated[str, AfterValidator(_known_scenario)]
# The id is part of URLs and of simulated user ids.
NewExperimentId = Annotated[str, AfterValidator(_usable_id)]


# --- Experiments -------------------------------------------------------------
class ExperimentOut(BaseModel):
    experiment_id: str
    name: str
    hypothesis: str | None = None
    primary_metric: str | None = None
    guardrail_metrics: list[str] = Field(default_factory=list)
    traffic_split: float
    min_effect: float
    start_date: datetime | None = None
    end_date: datetime | None = None
    status: str
    targeting: Targeting        # who can take part
    assigned_users: int         # 0: nothing to analyse yet


class ExperimentCreate(BaseModel):
    experiment_id: NewExperimentId
    name: str
    hypothesis: str = ""
    primary_metric: MetricName = "purchase_rate"
    guardrail_metrics: list[MetricName] = Field(default_factory=list)
    traffic_split: float = Field(default=0.5, gt=0, lt=1)
    min_effect: float = Field(default=DEFAULT_MIN_EFFECT, gt=0)
    start_date: datetime | None = None
    end_date: datetime | None = None
    targeting: Targeting = Targeting()      # everybody can take part


class DataRequest(BaseModel):
    """What to simulate for an experiment."""
    scenario: ScenarioName = "winner"
    n_users: int = Field(default=DEFAULT_USERS, ge=1_000, le=100_000)
    n_days: int = Field(default=DEFAULT_DAYS, ge=7, le=28)
    replace: bool = False       # delete the experiment's current data first


class DataLoadedOut(BaseModel):
    experiment_id: str
    scenario: str
    n_users: int
    n_events: int
    start_date: datetime
    end_date: datetime


class ScenarioOut(BaseModel):
    """One thing the simulator can do to an experiment's users."""
    name: str
    label: str
    description: str
    expected_verdict: str       # given enough users


# --- Stats -------------------------------------------------------------------
class TestResultOut(BaseModel):
    method: str
    statistic: float
    p_value: float
    estimate: float
    ci_lower: float
    ci_upper: float
    effect_size: float | None       # None for a ratio that is 0 in the control group
    significant: bool


class SRMOut(BaseModel):
    is_srm: bool
    chi2_stat: float
    p_value: float
    observed_split: float
    expected_split: float
    control_n: int
    treatment_n: int


class LateGroupOut(BaseModel):
    """Events that reached the warehouse more than 24 hours after they happened."""
    variant: str
    total_events: int
    late_events: int
    late_rate: float


class LateDayOut(LateGroupOut):
    date: date


class LateArrivalsOut(BaseModel):
    slowest_hours: float        # until then, a day's numbers can still change
    groups: list[LateGroupOut]
    days: list[LateDayOut]


class CUPEDOut(BaseModel):
    theta: float
    correlation: float
    variance_reduction_pct: float


class MetricOut(BaseModel):
    """One metric an experiment can use."""
    name: str
    label: str
    description: str
    lower_is_better: bool
    unit: str                       # "" if it has none
    decimals: int                   # how many to show


class MetricResultOut(MetricOut):
    role: str                       # "primary" | "guardrail" | "secondary"
    baseline: float                 # the control group's value
    treated: float                  # the treatment group's value, before CUPED
    relative_change: float | None   # None if the baseline is 0
    change: str                     # "better" | "worse" | "none", after correction
    adjusted_p_value: float         # test.p_value, corrected within its role
    test: TestResultOut             # what the decision uses
    unadjusted: TestResultOut | None    # the same test without CUPED
    cuped: CUPEDOut | None          # None for ratio metrics


class NoveltyOut(BaseModel):
    metric: str
    effect_by_week: list[float]
    early_effect: float
    stabilised_effect: float
    status: str                 # "none" | "possible" | "present"
    decay_ratio: float | None
    p_value: float | None
    recommended_min_duration_days: int


class BayesianOut(BaseModel):
    model: str
    prob_treatment_better: float
    expected_control_rate: float
    expected_treatment_rate: float
    expected_absolute_lift: float
    ci_lower: float
    ci_upper: float
    expected_loss_treatment: float
    expected_loss_control: float


class EffectPowerOut(BaseModel):
    """Can this many users reveal the smallest change worth detecting?"""
    min_effect: float               # absolute, in the primary metric's own unit
    achieved_power: float
    target_power: float
    current_n: int
    required_n: int


class CheckOut(BaseModel):
    name: str
    label: str
    status: str                 # "pass" | "warn" | "fail"
    detail: str


class DecisionOut(BaseModel):
    verdict: str                # "invalid" | "do_not_ship" | "keep_running" | "ship"
    reason: str
    checks: list[CheckOut]


class ResultsOut(BaseModel):
    experiment_id: str
    n_control: int
    n_treatment: int
    srm: SRMOut
    metrics: list[MetricResultOut]  # primary, then guardrails, then the rest
    without_data: list[str]         # labels of the metrics that are not among them
    always_valid_p: float           # of the primary metric
    novelty: NoveltyOut | None      # of the primary metric
    power: EffectPowerOut | None    # of the primary metric
    bayesian: BayesianOut
    decision: DecisionOut
    safe_to_ship: bool          # shorthand for decision.verdict == "ship"


class DayOut(BaseModel):
    """The primary metric at the end of one day, with all data up to then."""
    day: int                    # 1 = the first day
    date: date
    n_users: int
    estimate: float
    ci_lower: float
    ci_upper: float
    p_value: float              # valid only on the planned last day
    always_valid_p: float       # valid on every day


class LookOut(BaseModel):
    day: int
    boundary: float             # stop if the p-value is below this
    p_value: float | None       # None: this day has not come yet
    crossed: bool


class SequentialOut(BaseModel):
    """When could this experiment have been stopped? Each ``*_stop`` is a day."""
    metric: str
    alpha: float
    days: list[DayOut]
    looks: list[LookOut]        # O'Brien-Fleming
    peeking_stop: int | None    # first day with p < alpha; stopping there is not valid
    planned_stop: int | None
    always_valid_stop: int | None


class ExperimentVersion(BaseModel):
    experiment_id: str
    version: int
    name: str
    hypothesis: str | None = None
    primary_metric: str | None = None
    guardrail_metrics: list[str] = Field(default_factory=list)
    traffic_split: float
    min_effect: float
    status: str
    targeting: Targeting
    config_hash: str
    created_at: datetime | None = None


class VersionPublish(BaseModel):
    """Fields that can be changed in a new version (all optional; omitted fields
    inherit the current config)."""
    name: str | None = None
    hypothesis: str | None = None
    primary_metric: MetricName | None = None
    guardrail_metrics: list[MetricName] | None = None
    traffic_split: float | None = Field(default=None, gt=0, lt=1)
    min_effect: float | None = Field(default=None, gt=0)
    status: ExperimentStatus | None = None
    targeting: Targeting | None = None      # {} removes the rules


class AssignmentLookup(BaseModel):
    experiment_id: str
    user_id: str
    eligible: bool | None           # None: it depends on something we don't know about them
    because: dict                   # the user's attributes that decide that
    variant: str | None             # None: not eligible
    assigned_at: datetime | None    # None: not assigned yet, this is what they would get
    bucket: float                   # the user's hash bucket in [0, 1)
    traffic_split: float


class UserAssignments(BaseModel):
    user_id: str
    assignments: list[AssignmentLookup]


class PowerOut(BaseModel):
    baseline_rate: float
    mde: float
    alpha: float
    power: float
    n_per_variant: int
    total_n: int
    estimated_days_to_significance: float | None = None


class TimeseriesPoint(BaseModel):
    variant: str
    event_date: str
    active_users: int
    purchase_rate: float | None = None
    conversion_rate: float | None = None
    revenue: float | None = None
    ctr: float | None = None
    pageviews_per_session: float | None = None
    session_duration: float | None = None
    error_rate: float | None = None
    load_time_p50: float | None = None
    load_time_p95: float | None = None


class DidWeekOut(BaseModel):
    period: int
    treated: float
    control: float
    gap: float                  # treated - control, minus what it was before the launch
    ci_lower: float
    ci_upper: float


class DidScenarioOut(BaseModel):
    """A launch in one of two regions, simulated with a known effect."""
    true_effect: float
    launch_week: int            # the first week with the change
    n_stores: int               # per region
    att: float
    ci_lower: float
    ci_upper: float
    p_value: float
    parallel_trends_p: float
    after_vs_before: float      # two comparisons that look right and are not
    region_vs_region: float
    weeks: list[DidWeekOut]


class CausalOut(BaseModel):
    did: dict                   # the experiment's own revenue, before and during
    did_scenario: DidScenarioOut
    psm: dict
    synthetic_control: dict


class InterferenceOut(BaseModel):
    cluster: dict
    spillover: dict


class QueryResult(BaseModel):
    columns: list[str]
    rows: list[list]
    row_count: int
    truncated: bool


class PlanStepOut(BaseModel):
    depth: int                  # a step works on the rows of the deeper steps below it
    name: str                   # DuckDB's name for it, such as HASH_JOIN
    detail: str
    rows: int                   # rows it handed on
    rows_read: int | None       # only for scans: rows it had to look at
    ms: float                   # added up over all threads


class PlanOut(BaseModel):
    """What DuckDB did to answer a query."""
    total_ms: float             # how long the query took
    steps: list[PlanStepOut]    # the last step first


class BenchmarkOut(BaseModel):
    """One question, answered from raw events and from the dbt mart."""
    experiment_id: str
    n_events: int
    raw_ms: float
    mart_ms: float
    speedup: float
    rows_match: bool            # False: the marts are out of date
    raw_sql: str                # both ready to run
    mart_sql: str


def _test_out(t) -> TestResultOut:
    return TestResultOut(
        method=t.method, statistic=t.statistic, p_value=t.p_value,
        estimate=t.estimate, ci_lower=t.ci_lower, ci_upper=t.ci_upper,
        effect_size=None if math.isnan(t.effect_size) else t.effect_size,
        significant=t.significant,
    )


def metric_out(m: metrics.Metric) -> MetricOut:
    return MetricOut(
        name=m.name, label=m.label, description=m.description,
        lower_is_better=m.lower_is_better, unit=m.unit, decimals=m.decimals,
    )


def _metric_result_out(r: metrics.MetricResult) -> MetricResultOut:
    return MetricResultOut(
        **dict(metric_out(r.metric)), role=r.role,
        baseline=r.baseline, treated=r.treated,
        relative_change=r.relative_change, change=r.change,
        adjusted_p_value=r.adjusted_p_value,
        test=_test_out(r.test),
        unadjusted=_test_out(r.unadjusted) if r.unadjusted else None,
        cuped=CUPEDOut(
            theta=r.cuped.theta, correlation=r.cuped.correlation,
            variance_reduction_pct=r.cuped.variance_reduction_pct,
        ) if r.cuped else None,
    )


def results_to_schema(r: "analysis.AnalysisResult") -> ResultsOut:
    novelty = None
    if r.novelty is not None:
        n = r.novelty
        novelty = NoveltyOut(
            metric=n.metric, effect_by_week=n.effect_by_week,
            early_effect=n.early_effect, stabilised_effect=n.stabilised_effect,
            status=n.status, decay_ratio=n.decay_ratio, p_value=n.p_value,
            recommended_min_duration_days=n.recommended_min_duration_days,
        )
    return ResultsOut(
        experiment_id=r.experiment_id,
        n_control=r.n_control,
        n_treatment=r.n_treatment,
        srm=SRMOut(
            is_srm=r.srm.is_srm, chi2_stat=r.srm.chi2_stat, p_value=r.srm.p_value,
            observed_split=r.srm.observed_split, expected_split=r.srm.expected_split,
            control_n=r.srm.control_n, treatment_n=r.srm.treatment_n,
        ),
        metrics=[_metric_result_out(m) for m in r.metrics],
        without_data=[m.label for m in r.without_data],
        always_valid_p=r.always_valid_p,
        novelty=novelty,
        power=EffectPowerOut(
            min_effect=r.power.min_effect, achieved_power=r.power.achieved_power,
            target_power=r.power.target_power, current_n=r.power.current_n,
            required_n=r.power.required_n,
        ) if r.power else None,
        bayesian=BayesianOut(
            model=r.bayesian.model,
            prob_treatment_better=r.bayesian.prob_treatment_better,
            expected_control_rate=r.bayesian.expected_control_rate,
            expected_treatment_rate=r.bayesian.expected_treatment_rate,
            expected_absolute_lift=r.bayesian.expected_absolute_lift,
            ci_lower=r.bayesian.ci_lower,
            ci_upper=r.bayesian.ci_upper,
            expected_loss_treatment=r.bayesian.expected_loss_treatment,
            expected_loss_control=r.bayesian.expected_loss_control,
        ),
        decision=DecisionOut(
            verdict=r.decision.verdict,
            reason=r.decision.reason,
            checks=[
                CheckOut(name=c.name, label=c.label, status=c.status, detail=c.detail)
                for c in r.decision.checks
            ],
        ),
        safe_to_ship=r.decision.safe_to_ship,
    )
