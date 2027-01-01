"""The metric catalog: what an experiment can be judged on, and how each is tested.

Every metric comes from per-user totals in the ``experiment_metrics`` mart and has
one of two shapes, which decides its test:

* **mean** -- one number per user (revenue, bought or not). Welch's t-test on
  CUPED-adjusted values; the covariate is revenue before the experiment.
* **ratio** -- a total over a total (purchases / sessions). The delta method,
  because one user's sessions are not independent of each other.

Every metric here is better when it is higher, and "better" and "worse" below rely
on that. A metric where lower is better (refund rate, latency) would need to carry
its direction first.

An experiment picks one **primary** metric and any number of **guardrails**. The
rest of the catalog is still reported, as **secondary**. Each group gets its own
multiple-testing correction (see multiple_testing.py):

* primary    -- none: it is a single test, chosen before the experiment started;
* guardrails -- Bonferroni, because one false alarm blocks a good change;
* secondary  -- Benjamini-Hochberg; these are exploratory and decide nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable, Literal

import numpy as np
import pandas as pd

from stats_engine import cuped
from stats_engine.hypothesis import (
    TestResult, delta_method_ratio, linearize_ratio, t_test,
)
from stats_engine.multiple_testing import benjamini_hochberg, bonferroni

Role = Literal["primary", "guardrail", "secondary"]

_COVARIATE = "pre_exp_revenue"


@dataclass(frozen=True)
class Metric:
    name: str                        # also its column in the metric_timeseries mart
    label: str
    description: str
    numerator: str                   # per-user column in experiment_metrics
    denominator: str | None = None   # None: a mean over users


CATALOG: dict[str, Metric] = {
    m.name: m
    for m in (
        Metric("purchase_rate", "Purchase rate", "Purchases per session",
               "purchases", "sessions"),
        Metric("conversion_rate", "Conversion rate", "Share of users who bought",
               "converted"),
        Metric("revenue", "Revenue per user", "Average spend per user", "revenue"),
        Metric("ctr", "Click-through rate", "Clicks per pageview", "clicks", "pageviews"),
        Metric("pageviews_per_session", "Pageviews per session",
               "How much people browse in one visit", "pageviews", "sessions"),
    )
}


def get(name: str) -> Metric:
    try:
        return CATALOG[name]
    except KeyError:
        raise ValueError(
            f"unknown metric '{name}'; choose from {', '.join(CATALOG)}"
        ) from None


@dataclass(frozen=True)
class MetricResult:
    metric: Metric
    role: Role
    baseline: float                  # the control arm's value
    treated: float                   # the treatment arm's value, before CUPED
    test: TestResult                 # what the decision uses (CUPED for means)
    adjusted_p_value: float          # test.p_value, corrected within its role
    values: tuple[np.ndarray, np.ndarray]   # per user (control, treatment); see below
    unadjusted: TestResult | None = None    # the same test without CUPED
    cuped: cuped.CUPEDResult | None = None

    # ``values`` are numbers whose difference in means is exactly ``test.estimate``,
    # so a method written for means (the mSPRT) works on every metric.

    @property
    def change(self) -> Literal["better", "worse", "none"]:
        """The direction of a significant change, or "none"."""
        if not self.adjusted_p_value < self.test.alpha:
            return "none"
        return "better" if self.test.estimate > 0 else "worse"

    @property
    def relative_change(self) -> float | None:
        return self.test.estimate / self.baseline if self.baseline else None


def measure(
    metric: Metric, role: Role, control: pd.DataFrame, treatment: pd.DataFrame
) -> MetricResult:
    """Test one metric on its own, without a multiple-testing correction.

    Both frames hold one row per user: the metric's columns and the CUPED covariate.
    """
    num_c, num_t = (arm[metric.numerator].to_numpy(dtype=float) for arm in (control, treatment))
    if metric.denominator is not None:
        den_c, den_t = (
            arm[metric.denominator].to_numpy(dtype=float) for arm in (control, treatment)
        )
        test = delta_method_ratio(num_c, den_c, num_t, den_t)
        return MetricResult(
            metric, role, baseline=float(num_c.sum() / den_c.sum()),
            treated=float(num_t.sum() / den_t.sum()), test=test,
            adjusted_p_value=test.p_value,
            values=(linearize_ratio(num_c, den_c), linearize_ratio(num_t, den_t)),
        )
    adjusted = cuped.apply(
        num_c, control[_COVARIATE].to_numpy(), num_t, treatment[_COVARIATE].to_numpy()
    )
    values = (adjusted.adjusted_control, adjusted.adjusted_treatment)
    test = t_test(*values)
    return MetricResult(
        metric, role, baseline=float(num_c.mean()), treated=float(num_t.mean()), test=test,
        adjusted_p_value=test.p_value, values=values,
        unadjusted=t_test(num_c, num_t), cuped=adjusted,
    )


def evaluate(
    control: pd.DataFrame,
    treatment: pd.DataFrame,
    primary: str,
    guardrails: Iterable[str] = (),
) -> list[MetricResult]:
    """Test every metric in the catalog: the primary first, then the guardrails.

    The primary metric is never also a guardrail. Listing it twice would only make
    the Bonferroni correction stricter for the others.
    """
    guardrails = [g for g in dict.fromkeys(guardrails) if g != primary]
    rest = [name for name in CATALOG if name != primary and name not in guardrails]

    def family(names: list[str], role: Role, correct) -> list[MetricResult]:
        results = [measure(get(name), role, control, treatment) for name in names]
        adjusted = correct([r.test.p_value for r in results]).adjusted_p_values
        return [replace(r, adjusted_p_value=p) for r, p in zip(results, adjusted)]

    return [
        measure(get(primary), "primary", control, treatment),
        *family(guardrails, "guardrail", bonferroni),
        *family(rest, "secondary", benjamini_hochberg),
    ]
