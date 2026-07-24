"""CUPED variance reduction (Deng et al., 2013, Microsoft Research).

Used in production at Airbnb, Netflix, Booking.com, Microsoft. Core idea: use a
pre-experiment covariate X (e.g. the user's revenue in the 14 days before the
test) to remove the part of the outcome Y that was predictable before the
experiment even started. What remains has lower variance, so the same t-test
becomes more powerful -- equivalent to running a longer experiment for free.

    Y_cuped = Y - θ * (X - E[X]),   θ = Cov(Y, X) / Var(X)

Two correctness details:

* θ and E[X] are estimated on the POOLED data (both arms together). Estimating
  them per-arm would use post-treatment information and bias the adjustment.
* CUPED leaves E[Y] unchanged (it only subtracts a mean-zero term), so the
  treatment-effect estimate is unbiased; only its variance shrinks.

Variance reduction ≈ ρ² where ρ = corr(Y, X).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class CUPEDResult:
    adjusted_control: np.ndarray
    adjusted_treatment: np.ndarray
    theta: float
    correlation: float
    variance_reduction_pct: float


def apply(
    control_metric: np.ndarray,
    control_covariate: np.ndarray,
    treatment_metric: np.ndarray,
    treatment_covariate: np.ndarray,
) -> CUPEDResult:
    """Return CUPED-adjusted control and treatment metric arrays."""
    yc = np.asarray(control_metric, dtype=float)
    xc = np.asarray(control_covariate, dtype=float)
    yt = np.asarray(treatment_metric, dtype=float)
    xt = np.asarray(treatment_covariate, dtype=float)

    # Pool both arms to estimate theta and E[X] without using treatment info.
    y_all = np.concatenate([yc, yt])
    x_all = np.concatenate([xc, xt])

    var_x = np.var(x_all, ddof=1)
    if var_x == 0:
        # Covariate is constant -> no signal; adjustment is a no-op.
        return CUPEDResult(yc, yt, theta=0.0, correlation=0.0, variance_reduction_pct=0.0)

    cov_yx = np.cov(y_all, x_all, ddof=1)[0, 1]
    theta = cov_yx / var_x
    mean_x = x_all.mean()

    adj_c = yc - theta * (xc - mean_x)
    adj_t = yt - theta * (xt - mean_x)

    corr = np.corrcoef(y_all, x_all)[0, 1]
    var_before = np.var(y_all, ddof=1)
    var_after = np.var(np.concatenate([adj_c, adj_t]), ddof=1)
    reduction = 1 - var_after / var_before if var_before > 0 else 0.0

    return CUPEDResult(
        adjusted_control=adj_c,
        adjusted_treatment=adj_t,
        theta=float(theta),
        correlation=float(corr),
        variance_reduction_pct=float(reduction * 100),
    )
