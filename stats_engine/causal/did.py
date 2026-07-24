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
interaction supports the assumption; it can never prove it).
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import statsmodels.formula.api as smf


@dataclass
class DIDResult:
    att: float                       # average treatment effect on the treated
    std_err: float
    p_value: float
    ci_lower: float
    ci_upper: float
    parallel_trends_p: float | None  # pre-period trend-difference p (>0.05 supports DiD)
    n: int


def difference_in_differences(
    df: pd.DataFrame,
    outcome: str,
    treated_col: str = "treated",
    post_col: str = "post",
    time_col: str | None = None,
    alpha: float = 0.05,
) -> DIDResult:
    """Estimate the DiD ATT via OLS.

    ``df`` must contain ``outcome`` and 0/1 columns ``treated_col`` and
    ``post_col``. If ``time_col`` is given (a numeric time index), a parallel-
    trends pre-period test is run on the rows where ``post == 0``.
    """
    data = df.rename(
        columns={outcome: "_y", treated_col: "_treated", post_col: "_post"}
    )
    model = smf.ols("_y ~ _treated + _post + _treated:_post", data=data).fit()
    term = "_treated:_post"
    att = float(model.params[term])
    se = float(model.bse[term])
    p = float(model.pvalues[term])
    ci = model.conf_int(alpha=alpha).loc[term]

    parallel_p = None
    if time_col is not None:
        pre = data[data["_post"] == 0].rename(columns={time_col: "_t"})
        if pre["_t"].nunique() >= 2 and pre["_treated"].nunique() == 2:
            pre_model = smf.ols("_y ~ _treated + _t + _treated:_t", data=pre).fit()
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
