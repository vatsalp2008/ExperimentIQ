"""Core hypothesis tests.

Four tests, each with a specific correct use:

* **Welch's t-test** -- difference in means with UNequal variance assumed. Real
  experiment arms rarely have equal variance, and Welch's costs almost no power
  when they do, so it is strictly the safer default (see ADR-001).
* **Mann-Whitney U** -- non-parametric; use when the metric is heavily skewed
  (revenue almost always is) and the mean is dominated by a few whales.
* **Delta method for ratios** -- for user-level ratio metrics (CTR =
  clicks/pageviews). Running a t-test on per-user ratios uses the WRONG standard
  error because the ratio's variance depends on the covariance of numerator and
  denominator; the delta method is the correct approach (see ADR-003).
* **Quantile test** -- for percentiles of something users do many times (the p95 of
  all page loads). One user's page loads resemble each other, so counting each as
  independent evidence gives false alarms; this test doesn't (see ADR-016).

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

    return _z_test("delta_method_ratio", r_c, r_t, np.sqrt(var_c + var_t), alpha)


def _z_test(method: str, control: float, treatment: float, std_err: float, alpha: float) -> TestResult:
    """The difference between two estimates that are normally distributed."""
    diff = treatment - control
    z = diff / std_err if std_err > 0 else 0.0
    p = 2 * (1 - stats.norm.cdf(abs(z)))
    z_crit = stats.norm.ppf(1 - alpha / 2)

    return TestResult(
        method=method,
        statistic=float(z),
        p_value=float(p),
        estimate=float(diff),
        ci_lower=float(diff - z_crit * std_err),
        ci_upper=float(diff + z_crit * std_err),
        effect_size=float(diff / control) if control != 0 else float("nan"),  # relative lift
        significant=bool(p < alpha),
        alpha=alpha,
        std_err=float(std_err),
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


def quantile_test(
    control: tuple[np.ndarray, np.ndarray],
    treatment: tuple[np.ndarray, np.ndarray],
    quantile: float,
    alpha: float = 0.05,
) -> TestResult:
    """Compare a quantile of all values (0.95: the p95) between the arms.

    Each arm is ``(values, users)``: what was measured, and whom each value is from,
    as numbers starting at 0. Users without a value are not counted. Raises
    ``ValueError`` if there are too few values.
    """
    c, t = linearize_quantile(*control, quantile), linearize_quantile(*treatment, quantile)
    std_err = np.sqrt(c.var(ddof=1) / len(c) + t.var(ddof=1) / len(t))
    return _z_test("quantile_test", c.mean(), t.mean(), std_err, alpha)


def linearize_quantile(values: np.ndarray, users: np.ndarray, quantile: float) -> np.ndarray:
    """One arm's quantile as per-user values, for methods written for means.

    There is one for each user with a value. They average to the quantile, and the
    standard error of that average is the quantile's, so a z-test on them is
    :func:`quantile_test`. The standard error comes from Deng, Knoblich & Lu (2018),
    section 4.2:

    1. The share of values up to the quantile is a ratio metric: a user's values up to
       it, over all of that user's values. So the delta method gives its standard error
       ``s``, and allows for one user's values resembling each other.
    2. The values at the quantiles ``quantile - z*s`` and ``quantile + z*s`` enclose the
       true quantile 95% of the time. Half that width, over ``z``, is the standard error.
    """
    values = np.asarray(values, dtype=float)
    if len(values) == 0:
        raise ValueError("no values")
    estimate = np.quantile(values, quantile)
    per_user = np.bincount(users)
    up_to_estimate = np.bincount(users, weights=values <= estimate)
    counted = per_user > 0
    share = linearize_ratio(up_to_estimate[counted], per_user[counted])
    if len(share) < 2:
        raise ValueError("the values of one user say nothing about others")
    s = share.std(ddof=1) / np.sqrt(len(share))
    z = stats.norm.ppf(0.975)
    if not (s > 0 and z * s < min(quantile, 1 - quantile)):
        raise ValueError("too few values for this quantile")
    lower, upper = np.quantile(values, [quantile - z * s, quantile + z * s])
    std_err = (upper - lower) / (2 * z)
    # Somebody with more low values than expected pulls the quantile down.
    return estimate - (share - share.mean()) * (std_err / s)
