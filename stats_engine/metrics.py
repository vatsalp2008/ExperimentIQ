"""The metric catalog: what an experiment can be judged on, and how each is tested.

Every metric comes from per-user totals in the ``experiment_metrics`` mart and has
one of three shapes, which decides its test:

* **mean** -- one number per user (revenue, bought or not). Welch's t-test on
  CUPED-adjusted values; the covariate is revenue before the experiment.
* **ratio** -- a total over a total (purchases / sessions). The delta method,
  because one user's sessions are not independent of each other.
* **quantile** -- a percentile of something each user does many times (the p95 of
  all page loads). A test that allows for the same dependence (see ADR-016).

For most metrics more is better. For errors and load times less is, so each metric
carries its direction, and "better" and "worse" below follow it.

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
    TestResult, delta_method_ratio, linearize_quantile, linearize_ratio, quantile_test,
    t_test,
)
from stats_engine.multiple_testing import benjamini_hochberg, bonferroni

Role = Literal["primary", "guardrail", "secondary"]

_COVARIATE = "pre_exp_revenue"


class NotMeasurable(ValueError):
    """There is nothing to compare: no data for this metric, or no differences in it."""


@dataclass(frozen=True)
class Metric:
    name: str                        # also its column in the metric_timeseries mart
    label: str
    description: str
    numerator: str                   # per-user column in experiment_metrics
    denominator: str | None = None   # a ratio's second column
    quantile: float | None = None    # then the column holds a list of values per user
    lower_is_better: bool = False
    unit: str = ""
    decimals: int = 4                # how many of them to show

    def gain(self, difference: float) -> float:
        """A difference in this metric as an improvement: positive is good."""
        return -difference if self.lower_is_better else difference

    def show(self, value: float, sign: str = "") -> str:
        """``value`` as people read it. ``sign="+"`` shows that it is a difference."""
        # The "z" makes that 0 instead of -0.
        return f"{value:{sign}z.{self.decimals}f}" + (self.unit and f" {self.unit}")


CATALOG: dict[str, Metric] = {
    m.name: m
    for m in (
        Metric("purchase_rate", "Purchase rate", "Purchases per session",
               "purchases", "sessions"),
        Metric("conversion_rate", "Conversion rate", "Share of users who bought",
               "converted"),
        Metric("revenue", "Revenue per user", "Average spend per user", "revenue",
               decimals=2),
        Metric("ctr", "Click-through rate", "Clicks per pageview", "clicks", "pageviews"),
        Metric("pageviews_per_session", "Pageviews per session",
               "How much people browse in one visit", "pageviews", "sessions"),
        Metric("session_duration", "Session duration",
               "Time from the first to the last action of a visit",
               "session_seconds", "sessions", unit="s", decimals=1),
        Metric("error_rate", "Error rate", "Share of pages that failed to load",
               "page_errors", "checked_pageviews", lower_is_better=True),
        Metric("load_time_p50", "Load time (median)", "Half of all pages load faster",
               "load_times", quantile=0.50, lower_is_better=True, unit="ms", decimals=0),
        Metric("load_time_p95", "Load time (p95)", "95% of all pages load faster",
               "load_times", quantile=0.95, lower_is_better=True, unit="ms", decimals=0),
    )
}


# What measure() needs to know about every user: columns of experiment_metrics.
USER_COLUMNS = sorted(
    {c for m in CATALOG.values() for c in (m.numerator, m.denominator) if c} | {_COVARIATE}
)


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
        """What a significant change means, or "none"."""
        if not self.adjusted_p_value < self.test.alpha:
            return "none"
        return "better" if self.metric.gain(self.test.estimate) > 0 else "worse"

    @property
    def relative_change(self) -> float | None:
        return self.test.estimate / self.baseline if self.baseline else None


def measure(
    metric: Metric, role: Role, control: pd.DataFrame, treatment: pd.DataFrame
) -> MetricResult:
    """Test one metric on its own, without a multiple-testing correction.

    Both frames hold one row per user: the metric's columns and the CUPED covariate.
    Raises :class:`NotMeasurable` if the data says nothing about this metric.
    """
    try:
        if metric.quantile is not None:
            result = _measure_quantile(metric, role, control, treatment)
        elif metric.denominator is not None:
            result = _measure_ratio(metric, role, control, treatment)
        else:
            result = _measure_mean(metric, role, control, treatment)
        if not result.test.std_err > 0:
            raise ValueError("the same for everybody")
    except ValueError as e:                 # for example, nobody opened a page
        raise NotMeasurable(f"{metric.label}: {e}") from e
    return result


def _measure_mean(metric, role, control, treatment) -> MetricResult:
    num_c, num_t = _column(metric.numerator, control, treatment)
    if num_c.std() == num_t.std() == 0:
        raise ValueError("the same for everybody")
    pre_c, pre_t = _column(_COVARIATE, control, treatment)
    adjusted = cuped.apply(num_c, pre_c, num_t, pre_t)
    values = (adjusted.adjusted_control, adjusted.adjusted_treatment)
    test = t_test(*values)
    return MetricResult(
        metric, role, baseline=float(num_c.mean()), treated=float(num_t.mean()), test=test,
        adjusted_p_value=test.p_value, values=values,
        unadjusted=t_test(num_c, num_t), cuped=adjusted,
    )


def _measure_ratio(metric, role, control, treatment) -> MetricResult:
    num_c, num_t = _column(metric.numerator, control, treatment)
    den_c, den_t = _column(metric.denominator, control, treatment)
    test = delta_method_ratio(num_c, den_c, num_t, den_t)
    return MetricResult(
        metric, role, baseline=float(num_c.sum() / den_c.sum()),
        treated=float(num_t.sum() / den_t.sum()), test=test, adjusted_p_value=test.p_value,
        values=(linearize_ratio(num_c, den_c), linearize_ratio(num_t, den_t)),
    )


def _measure_quantile(metric, role, control, treatment) -> MetricResult:
    arms = [_all_values(arm[metric.numerator]) for arm in (control, treatment)]
    test = quantile_test(*arms, metric.quantile)
    return MetricResult(
        metric, role, baseline=float(np.quantile(arms[0][0], metric.quantile)),
        treated=float(np.quantile(arms[1][0], metric.quantile)), test=test,
        adjusted_p_value=test.p_value,
        values=tuple(linearize_quantile(*arm, metric.quantile) for arm in arms),
    )


def _column(name: str, *arms: pd.DataFrame) -> list[np.ndarray]:
    return [arm[name].to_numpy(dtype=float) for arm in arms]


def _all_values(lists: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """One list per user -> every value, and the number of the user it is from."""
    lists = lists.to_numpy()
    users = np.repeat(np.arange(len(lists)), [len(x) for x in lists])
    return np.concatenate([*lists, np.empty(0)]), users


def evaluate(
    control: pd.DataFrame,
    treatment: pd.DataFrame,
    primary: str,
    guardrails: Iterable[str] = (),
) -> list[MetricResult]:
    """Test every metric in the catalog: the primary first, then the guardrails.

    The primary metric is never also a guardrail. Listing it twice would only make
    the Bonferroni correction stricter for the others.

    A metric without data is left out, except the primary one: that raises
    :class:`NotMeasurable`.
    """
    guardrails = [g for g in dict.fromkeys(guardrails) if g != primary]
    rest = [name for name in CATALOG if name != primary and name not in guardrails]

    def family(names: list[str], role: Role, correct) -> list[MetricResult]:
        results = []
        for name in names:
            try:
                results.append(measure(get(name), role, control, treatment))
            except NotMeasurable:
                pass                # the caller sees that it is missing
        adjusted = correct([r.test.p_value for r in results]).adjusted_p_values
        return [replace(r, adjusted_p_value=p) for r, p in zip(results, adjusted)]

    return [
        measure(get(primary), "primary", control, treatment),
        *family(guardrails, "guardrail", bonferroni),
        *family(rest, "secondary", benjamini_hochberg),
    ]
