"""Synthetic Control Method (Abadie et al.).

When only ONE unit is treated (a country, a market, a store) and randomization is
impossible, Difference-in-Differences leans hard on the parallel-trends
assumption: it uses a single (or simple-average) control whose trend may not
match the treated unit's. Synthetic control instead builds a *bespoke* control —
a weighted combination of untreated "donor" units chosen so their weighted
pre-intervention trajectory tracks the treated unit as closely as possible. The
post-intervention gap between the treated unit and this synthetic twin is the
estimated effect.

Used at Google/Facebook for policy-style impact measurement and in the original
economics literature (Abadie, Diamond, Hainmueller 2010 — California tobacco).

Weights w are constrained to be non-negative and sum to 1 (a convex combination,
so no extrapolation beyond the donor pool), fit by minimizing the pre-period
squared error:  min_w || treated_pre − donors_pre · w ||²  s.t.  w ≥ 0, Σw = 1.

A good pre-period fit (low RMSE) is the credibility check: if the synthetic twin
can't track the treated unit *before* the intervention, the post-period gap is
not trustworthy.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize


@dataclass
class SyntheticControlResult:
    weights: list[float]
    pre_rmse: float
    att: float                     # mean post-intervention gap (treated − synthetic)
    effect_by_period: list[float]  # post-intervention gaps
    treated: list[float]           # full observed treated series
    synthetic: list[float]         # full synthetic-control series
    treatment_start: int           # index of the first post-intervention period


def fit(
    treated: np.ndarray,
    donors: np.ndarray,
    treatment_start: int,
) -> SyntheticControlResult:
    """Fit a synthetic control.

    ``treated`` is a length-T series; ``donors`` is a T×J matrix of J donor unit
    series; ``treatment_start`` is the index of the first post-intervention
    period. Weights are fit on periods ``[0, treatment_start)``.
    """
    treated = np.asarray(treated, dtype=float)
    donors = np.asarray(donors, dtype=float)
    if donors.ndim != 2 or donors.shape[0] != treated.shape[0]:
        raise ValueError("donors must be T×J aligned with the treated series")
    if not 0 < treatment_start < treated.shape[0]:
        raise ValueError("treatment_start must be within the series")

    n_donors = donors.shape[1]
    pre_t = treated[:treatment_start]
    pre_d = donors[:treatment_start]

    def objective(w: np.ndarray) -> float:
        resid = pre_t - pre_d @ w
        return float(resid @ resid)

    w0 = np.full(n_donors, 1.0 / n_donors)
    constraints = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0}]
    bounds = [(0.0, 1.0)] * n_donors
    res = minimize(objective, w0, method="SLSQP", bounds=bounds,
                   constraints=constraints, options={"maxiter": 1000, "ftol": 1e-12})
    w = np.clip(res.x, 0, None)
    w = w / w.sum() if w.sum() > 0 else w0

    synthetic = donors @ w
    gap = treated - synthetic
    pre_rmse = float(np.sqrt(np.mean((pre_t - pre_d @ w) ** 2)))
    post_gap = gap[treatment_start:]

    return SyntheticControlResult(
        weights=[float(x) for x in w],
        pre_rmse=pre_rmse,
        att=float(np.mean(post_gap)),
        effect_by_period=[float(x) for x in post_gap],
        treated=[float(x) for x in treated],
        synthetic=[float(x) for x in synthetic],
        treatment_start=treatment_start,
    )
