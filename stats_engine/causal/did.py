"""Difference-in-Differences (DiD).

Use when you cannot randomize -- e.g. a feature is shipped to one country and you
want its causal effect. DiD compares the before/after change in the treated group
to the before/after change in a control group, cancelling out any fixed
differences between the groups and any shared time trend:

    ATT = (treated_post - treated_pre) - (control_post - control_pre)

Equivalently, the coefficient on the treated x post interaction in the OLS model

    outcome ~ treated + post + treated:post

Key assumption: **parallel trends** -- absent treatment, the two groups would
have moved in parallel. We test it by checking that the groups had no
significantly different trend in the PRE period (a non-significant pre-trend
interaction supports the assumption; it can never prove it). :func:`gap_by_period`
shows the same thing period by period.

Measuring the same users or stores again and again does not give independent rows, so
the standard errors have to be clustered by unit. Without that, a "95%" interval held
the true effect in 78% of simulated panels whose noise carries over from week to week,
and in 99.9% (twice as wide as needed) of before/after pairs. Clustered: 95% to 96%.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import statsmodels.formula.api as smf

from stats_engine.hypothesis import t_test


@dataclass
class DIDResult:
    att: float                       # average treatment effect on the treated
    std_err: float
    p_value: float
    ci_lower: float
    ci_upper: float
    parallel_trends_p: float | None  # pre-period trend-difference p (>0.05 supports DiD)
    n: int


def _fit(formula: str, data: pd.DataFrame, unit_col: str | None):
    model = smf.ols(formula, data=data)
    if unit_col is None:
        return model.fit()
    units = pd.factorize(data[unit_col])[0]
    return model.fit(cov_type="cluster", cov_kwds={"groups": units}, use_t=True)


def difference_in_differences(
    df: pd.DataFrame,
    outcome: str,
    treated_col: str = "treated",
    post_col: str = "post",
    time_col: str | None = None,
    unit_col: str | None = None,
    alpha: float = 0.05,
) -> DIDResult:
    """Estimate the DiD ATT via OLS.

    ``df`` must contain ``outcome`` and 0/1 columns ``treated_col`` and
    ``post_col``. If ``time_col`` is given (a numeric time index), a parallel-
    trends pre-period test is run on the rows where ``post == 0``.

    ``unit_col`` says who was measured. Pass it whenever the same users or stores
    appear in more than one row. Leave it out only if every row is someone else.
    """
    data = df.rename(
        columns={outcome: "_y", treated_col: "_treated", post_col: "_post"}
    )
    model = _fit("_y ~ _treated + _post + _treated:_post", data, unit_col)
    term = "_treated:_post"
    att = float(model.params[term])
    se = float(model.bse[term])
    p = float(model.pvalues[term])
    ci = model.conf_int(alpha=alpha).loc[term]

    parallel_p = None
    if time_col is not None:
        pre = data[data["_post"] == 0].rename(columns={time_col: "_t"})
        if pre["_t"].nunique() >= 2 and pre["_treated"].nunique() == 2:
            pre_model = _fit("_y ~ _treated + _t + _treated:_t", pre, unit_col)
            parallel_p = float(pre_model.pvalues["_treated:_t"])

    return DIDResult(
        att=att,
        std_err=se,
        p_value=p,
        ci_lower=float(ci[0]),
        ci_upper=float(ci[1]),
        parallel_trends_p=parallel_p,
        n=int(model.nobs),
    )


@dataclass
class PeriodGap:
    """One period: both groups' averages, and how far apart they moved."""
    period: int
    treated: float
    control: float
    gap: float              # treated - control, minus what it was before the launch
    ci_lower: float
    ci_upper: float


def gap_by_period(
    df: pd.DataFrame,
    outcome: str,
    unit_col: str,
    time_col: str,
    treated_col: str = "treated",
    post_col: str = "post",
    alpha: float = 0.05,
) -> list[PeriodGap]:
    """DiD for every single period, also known as an event study.

    Every unit is compared with its own average before the launch. The gap is how much
    more the treated units changed than the control units. Before the launch it should
    hover around zero, which is what parallel trends look like; afterwards it shows the
    effect arriving, growing or fading. If every unit has a row for every period, the
    gaps after the launch average to the ATT.

    Needs at least two periods before the launch.
    """
    usual = df[df[post_col] == 0].groupby(unit_col)[outcome].mean()
    data = df.assign(_change=df[outcome] - df[unit_col].map(usual))

    gaps = []
    for period, rows in data.groupby(time_col):
        control, treated = (rows[rows[treated_col] == arm] for arm in (0, 1))
        test = t_test(control["_change"], treated["_change"], alpha=alpha)
        gaps.append(PeriodGap(
            period=int(period), treated=float(treated[outcome].mean()),
            control=float(control[outcome].mean()), gap=test.estimate,
            ci_lower=test.ci_lower, ci_upper=test.ci_upper,
        ))
    return gaps
