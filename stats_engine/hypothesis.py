"""Core hypothesis tests.

Three tests, each with a specific correct use:

* **Welch's t-test** -- difference in means with UNequal variance assumed. Real
  experiment arms rarely have equal variance, and Welch's costs almost no power
  when they do, so it is strictly the safer default (see ADR-001).
* **Mann-Whitney U** -- non-parametric; use when the metric is heavily skewed
  (revenue almost always is) and the mean is dominated by a few whales.
* **Delta method for ratios** -- for user-level ratio metrics (CTR =
  clicks/pageviews). Running a t-test on per-user ratios uses the WRONG standard
  error because the ratio's variance depends on the covariance of numerator and
  denominator; the delta method is the correct approach (see ADR-003).

All tests report ``treatment - control`` so a positive estimate means treatment
is higher.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import stats


@dataclass
class TestResult:
    method: str
    statistic: float
    p_value: float
    estimate: float          # point estimate of treatment - control
    ci_lower: float
    ci_upper: float
    effect_size: float       # Cohen's d (t-test) or rank-biserial (MWU)
    significant: bool
    alpha: float
    std_err: float = float("nan")   # of the estimate; NaN where it has none (MWU)


def t_test(
    control: np.ndarray,
    treatment: np.ndarray,
    alpha: float = 0.05,
) -> TestResult:
    """Welch's two-sided t-test on the difference in means (treatment - control)."""
    control = np.asarray(control, dtype=float)
    treatment = np.asarray(treatment, dtype=float)

    res = stats.ttest_ind(treatment, control, equal_var=False)
    ci = res.confidence_interval(confidence_level=1 - alpha)

    # Cohen's d using pooled standard deviation.
    nc, nt = len(control), len(treatment)
    vc, vt = np.var(control, ddof=1), np.var(treatment, ddof=1)
    pooled_sd = np.sqrt(((nc - 1) * vc + (nt - 1) * vt) / (nc + nt - 2))
    cohens_d = (treatment.mean() - control.mean()) / pooled_sd if pooled_sd > 0 else 0.0

    return TestResult(
        method="welch_t_test",
        statistic=float(res.statistic),
        p_value=float(res.pvalue),
        estimate=float(treatment.mean() - control.mean()),
        ci_lower=float(ci.low),
        ci_upper=float(ci.high),
        effect_size=float(cohens_d),
        significant=bool(res.pvalue < alpha),
        alpha=alpha,
        std_err=float(np.sqrt(vc / nc + vt / nt)),
    )


def mann_whitney(
    control: np.ndarray,
    treatment: np.ndarray,
    alpha: float = 0.05,
) -> TestResult:
    """Non-parametric Mann-Whitney U test with rank-biserial effect size."""
    control = np.asarray(control, dtype=float)
    treatment = np.asarray(treatment, dtype=float)

    res = stats.mannwhitneyu(treatment, control, alternative="two-sided")
    nc, nt = len(control), len(treatment)
    # Rank-biserial correlation: 0 = no effect, >0 = treatment stochastically larger.
    rank_biserial = 2 * res.statistic / (nc * nt) - 1

    return TestResult(
        method="mann_whitney_u",
        statistic=float(res.statistic),
        p_value=float(res.pvalue),
        estimate=float(np.median(treatment) - np.median(control)),
        ci_lower=float("nan"),   # MWU tests stochastic dominance, not a mean diff
        ci_upper=float("nan"),
        effect_size=float(rank_biserial),
        significant=bool(res.pvalue < alpha),
        alpha=alpha,
    )


def delta_method_ratio(
    control_num: np.ndarray,
    control_denom: np.ndarray,
    treatment_num: np.ndarray,
    treatment_denom: np.ndarray,
    alpha: float = 0.05,
) -> TestResult:
    """Compare a user-level ratio metric (sum(num)/sum(denom)) across arms.

    The ratio for an arm is mean(num) / mean(denom). Its sampling variance is
    obtained by the delta method:

        Var(R) = (1 / (n * mean(denom)^2))
                 * (var(num) - 2*R*cov(num, denom) + R^2 * var(denom))
    """
    def ratio_and_var(num: np.ndarray, denom: np.ndarray) -> tuple[float, float]:
        num = np.asarray(num, dtype=float)
        denom = np.asarray(denom, dtype=float)
        n = len(num)
        mu_d = denom.mean()
        if mu_d == 0:
            raise ValueError("mean of denominator is 0; ratio undefined")
        r = num.mean() / mu_d
        var_n = np.var(num, ddof=1)
        var_d = np.var(denom, ddof=1)
        cov_nd = np.cov(num, denom, ddof=1)[0, 1]
        var_r = (var_n - 2 * r * cov_nd + r ** 2 * var_d) / (n * mu_d ** 2)
        return r, var_r

    r_c, var_c = ratio_and_var(control_num, control_denom)
    r_t, var_t = ratio_and_var(treatment_num, treatment_denom)

    diff = r_t - r_c
    se = np.sqrt(var_c + var_t)
    z = diff / se if se > 0 else 0.0
    p = 2 * (1 - stats.norm.cdf(abs(z)))
    z_crit = stats.norm.ppf(1 - alpha / 2)

    return TestResult(
        method="delta_method_ratio",
        statistic=float(z),
        p_value=float(p),
        estimate=float(diff),
        ci_lower=float(diff - z_crit * se),
        ci_upper=float(diff + z_crit * se),
        effect_size=float(diff / r_c) if r_c != 0 else float("nan"),  # relative lift
        significant=bool(p < alpha),
        alpha=alpha,
        std_err=float(se),
    )


def linearize_ratio(num: np.ndarray, denom: np.ndarray) -> np.ndarray:
    """One arm's ratio metric as per-user values, for methods written for means.

    The values average to ``sum(num) / sum(denom)`` and the standard error of that
    average is the delta method's, so a t-test on them reproduces
    :func:`delta_method_ratio`. It is the same first-order expansion, kept per user:

        value_i = R + (num_i - R * denom_i) / mean(denom)
    """
    num = np.asarray(num, dtype=float)
    denom = np.asarray(denom, dtype=float)
    mu_d = denom.mean()
    if mu_d == 0:
        raise ValueError("mean of denominator is 0; ratio undefined")
    r = num.mean() / mu_d
    return r + (num - r * denom) / mu_d
