"""Pydantic request/response models for the API."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

import analysis
from assignment_service.models import ExperimentStatus
from config import DEFAULT_MIN_EFFECT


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


class ExperimentCreate(BaseModel):
    experiment_id: str
    name: str
    hypothesis: str = ""
    primary_metric: str = "purchase_rate"
    guardrail_metrics: list[str] = Field(default_factory=list)
    traffic_split: float = Field(default=0.5, gt=0, lt=1)
    min_effect: float = Field(default=DEFAULT_MIN_EFFECT, gt=0)
    start_date: datetime | None = None
    end_date: datetime | None = None


# --- Stats -------------------------------------------------------------------
class TestResultOut(BaseModel):
    method: str
    statistic: float
    p_value: float
    estimate: float
    ci_lower: float
    ci_upper: float
    effect_size: float
    significant: bool


class SRMOut(BaseModel):
    is_srm: bool
    chi2_stat: float
    p_value: float
    observed_split: float
    expected_split: float
    control_n: int
    treatment_n: int


class CUPEDOut(BaseModel):
    theta: float
    correlation: float
    variance_reduction_pct: float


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
    revenue_welch: TestResultOut
    revenue_cuped_welch: TestResultOut
    cuped: CUPEDOut
    purchase_rate_delta: TestResultOut
    ctr_delta: TestResultOut
    always_valid_p: float
    obf_nominal_boundaries: list[float]
    novelty: NoveltyOut | None
    corrected: dict
    bayesian: BayesianOut
    decision: DecisionOut
    safe_to_ship: bool          # shorthand for decision.verdict == "ship"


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
    config_hash: str
    created_at: datetime | None = None


class VersionPublish(BaseModel):
    """Fields that can be changed in a new version (all optional; omitted fields
    inherit the current config)."""
    name: str | None = None
    hypothesis: str | None = None
    primary_metric: str | None = None
    guardrail_metrics: list[str] | None = None
    traffic_split: float | None = Field(default=None, gt=0, lt=1)
    min_effect: float | None = Field(default=None, gt=0)
    status: ExperimentStatus | None = None


class AssignmentLookup(BaseModel):
    experiment_id: str
    user_id: str
    variant: str
    bucket: float          # the user's hash bucket in [0, 1)
    traffic_split: float
    eligible: bool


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
    mean_revenue: float | None = None
    conversion_rate: float | None = None
    ctr: float | None = None


class CausalOut(BaseModel):
    did: dict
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


def _test_out(t) -> TestResultOut:
    return TestResultOut(
        method=t.method, statistic=t.statistic, p_value=t.p_value,
        estimate=t.estimate, ci_lower=t.ci_lower, ci_upper=t.ci_upper,
        effect_size=t.effect_size, significant=t.significant,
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
        revenue_welch=_test_out(r.revenue_welch),
        revenue_cuped_welch=_test_out(r.revenue_welch_cuped),
        cuped=CUPEDOut(
            theta=r.revenue_cuped.theta, correlation=r.revenue_cuped.correlation,
            variance_reduction_pct=r.revenue_cuped.variance_reduction_pct,
        ),
        purchase_rate_delta=_test_out(r.purchase_rate_delta),
        ctr_delta=_test_out(r.ctr_delta),
        always_valid_p=r.always_valid_p,
        obf_nominal_boundaries=r.obf_boundary.nominal_p_boundaries,
        novelty=novelty,
        corrected=r.corrected,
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
