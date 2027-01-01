"""Propensity Score Matching (PSM).

Use when treatment was self-selected rather than randomized -- e.g. users who
opted into a feature vs. those who didn't. Naively comparing them is biased
because opt-in users differ systematically (they were more engaged to begin
with). PSM estimates each unit's probability of being treated (the propensity
score) from pre-treatment covariates, then matches each treated unit to the
untreated unit with the most similar score, so we compare like with like.

Output: the ATT (average treatment effect on the treated) and a covariate
balance report -- the standardized mean difference (SMD) of each covariate before
vs. after matching. Good matching drives every |SMD| below ~0.1; a large residual
SMD means matching failed and the estimate is untrustworthy.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import NearestNeighbors
from sklearn.preprocessing import StandardScaler


@dataclass
class PSMResult:
    att: float
    att_std_err: float
    n_treated: int
    n_matched_controls: int
    smd_before: dict[str, float] = field(default_factory=dict)
    smd_after: dict[str, float] = field(default_factory=dict)


def _smd(treated: np.ndarray, control: np.ndarray) -> float:
    """Standardized mean difference between two samples of one covariate."""
    mt, mc = treated.mean(), control.mean()
    pooled = np.sqrt((treated.var(ddof=1) + control.var(ddof=1)) / 2)
    return float((mt - mc) / pooled) if pooled > 0 else 0.0


def propensity_score_matching(
    df: pd.DataFrame,
    treatment_col: str,
    covariates: list[str],
    outcome: str,
    n_neighbors: int = 1,
    random_state: int = 0,
) -> PSMResult:
    """1-to-``n_neighbors`` nearest-neighbour matching on the propensity score."""
    data = df[[treatment_col, outcome] + covariates].dropna().copy()
    t = data[treatment_col].to_numpy().astype(int)
    X = data[covariates].to_numpy(dtype=float)

    # Estimate propensity scores from standardized covariates. Match on the
    # propensity LOGIT (linear predictor) rather than the probability: standard
    # practice, because it spreads out the tails where probabilities saturate
    # near 0/1 and gives better balance.
    Xs = StandardScaler().fit_transform(X)
    lr = LogisticRegression(max_iter=1000, random_state=random_state)
    lr.fit(Xs, t)
    prob = lr.predict_proba(Xs)[:, 1]
    propensity = np.clip(prob, 1e-6, 1 - 1e-6)
    propensity = np.log(propensity / (1 - propensity))  # logit

    treated_mask = t == 1
    control_mask = ~treated_mask
    y = data[outcome].to_numpy(dtype=float)

    ps_treated = propensity[treated_mask].reshape(-1, 1)
    ps_control = propensity[control_mask].reshape(-1, 1)
    y_treated = y[treated_mask]
    y_control = y[control_mask]

    # Match each treated unit to its nearest control unit(s) by propensity score.
    nn = NearestNeighbors(n_neighbors=min(n_neighbors, len(ps_control)))
    nn.fit(ps_control)
    _, idx = nn.kneighbors(ps_treated)

    matched_y = y_control[idx].mean(axis=1)          # mean outcome of matches
    pair_effects = y_treated - matched_y
    att = float(pair_effects.mean())
    att_se = float(pair_effects.std(ddof=1) / np.sqrt(len(pair_effects)))

    # Balance before vs. after matching. Matching is with replacement, so a control
    # used for several treated units must count that many times here too: the ATT
    # weights it that way, and balance has to describe the sample the ATT uses.
    Xc_all = X[control_mask]
    Xt_all = X[treated_mask]
    Xc_matched = Xc_all[idx.ravel()]
    smd_before, smd_after = {}, {}
    for j, cov in enumerate(covariates):
        smd_before[cov] = _smd(Xt_all[:, j], Xc_all[:, j])
        smd_after[cov] = _smd(Xt_all[:, j], Xc_matched[:, j])

    return PSMResult(
        att=att,
        att_std_err=att_se,
        n_treated=int(treated_mask.sum()),
        n_matched_controls=int(len(np.unique(idx))),
        smd_before=smd_before,
        smd_after=smd_after,
    )
