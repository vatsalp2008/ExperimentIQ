"""Sequential testing: safe interim looks without inflating Type I error.

The peeking problem: if you check an experiment daily and stop the first time
p < 0.05, your true false-positive rate climbs toward ~30%, because you get many
independent chances to cross the threshold. Group-sequential boundaries fix this
by using a stricter threshold at each interim look so the OVERALL Type I error
stays at α.

Two boundary families (both computed here exactly from the joint distribution of
the interim z-statistics, then verified by simulation in tests):

* **O'Brien-Fleming** -- very strict early, near-nominal at the end. The most
  common choice: you rarely stop early on noise, but pay almost nothing at the
  final look.
* **Pocock** -- a constant threshold at every look; spends alpha evenly.

Plus an **mSPRT always-valid p-value** (Johari et al., 2015): a p-value that is
valid at every sample size simultaneously, so you may peek continuously.

Boundary model: with K equally-spaced looks the interim z-statistics
Z_1..Z_K are multivariate normal under the null with
Cov(Z_j, Z_k) = sqrt(t_j / t_k) for j <= k, where t_k = k/K is the information
fraction. A boundary shape s_k is scaled by a constant c chosen so that
P(any |Z_k| > c*s_k) = α.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from scipy import optimize
from scipy.stats import multivariate_normal, norm


@dataclass(frozen=True)
class Boundary:
    method: str
    n_looks: int
    alpha: float
    z_boundaries: tuple[float, ...]          # critical |z| at each look
    nominal_p_boundaries: tuple[float, ...]  # equivalent two-sided nominal p at each look


def _information_cov(n_looks: int) -> np.ndarray:
    t = np.arange(1, n_looks + 1) / n_looks
    cov = np.empty((n_looks, n_looks))
    for j in range(n_looks):
        for k in range(n_looks):
            lo, hi = min(t[j], t[k]), max(t[j], t[k])
            cov[j, k] = np.sqrt(lo / hi)
    return cov


def _fwer(z_bounds: np.ndarray, cov: np.ndarray) -> float:
    """P(cross any boundary) under the null for two-sided boundaries."""
    mvn = multivariate_normal(mean=np.zeros(len(z_bounds)), cov=cov, allow_singular=True)
    # SciPy integrates with random points. Fixing them makes the same experiment
    # show the same bounds every time.
    p_no_cross = mvn.cdf(z_bounds, lower_limit=-z_bounds, rng=np.random.default_rng(0))
    return 1 - float(p_no_cross)


def _calibrate(shape: np.ndarray, n_looks: int, alpha: float) -> np.ndarray:
    """Scale ``shape`` by a constant c so that family-wise error == alpha."""
    cov = _information_cov(n_looks)

    def objective(c: float) -> float:
        return _fwer(c * shape, cov) - alpha

    c = optimize.brentq(objective, 0.5, 12.0, xtol=1e-6)
    return c * shape


@lru_cache
def obrien_fleming_boundary(n_looks: int, alpha: float = 0.05) -> Boundary:
    t = np.arange(1, n_looks + 1) / n_looks
    z = _calibrate(1.0 / np.sqrt(t), n_looks, alpha)  # OBF shape ~ 1/sqrt(t)
    return _to_boundary("obrien_fleming", n_looks, alpha, z)


@lru_cache
def pocock_boundary(n_looks: int, alpha: float = 0.05) -> Boundary:
    z = _calibrate(np.ones(n_looks), n_looks, alpha)  # flat shape
    return _to_boundary("pocock", n_looks, alpha, z)


def _to_boundary(method: str, n_looks: int, alpha: float, z: np.ndarray) -> Boundary:
    return Boundary(
        method=method,
        n_looks=n_looks,
        alpha=alpha,
        z_boundaries=tuple(float(zi) for zi in z),
        nominal_p_boundaries=tuple(float(2 * norm.sf(zi)) for zi in z),
    )


@dataclass(frozen=True)
class Look:
    """One planned interim look."""
    day: int
    boundary: float           # stop if the p-value is below this
    p_value: float | None     # None: that day has not come yet

    @property
    def crossed(self) -> bool:
        return self.p_value is not None and self.p_value < self.boundary


def planned_looks(
    p_by_day: dict[int, float], planned_days: int, n_looks: int = 5, alpha: float = 0.05
) -> list[Look]:
    """O'Brien-Fleming looks, spread evenly over the planned length of an experiment.

    The days come from the plan and not from the data so far. Otherwise every new day
    would move the looks, which is peeking again. ``p_by_day`` maps a day (1 = the
    first) to the p-value of everything collected up to then.
    """
    days = sorted({max(1, round(planned_days * k / n_looks)) for k in range(1, n_looks + 1)})
    bounds = obrien_fleming_boundary(len(days), alpha).nominal_p_boundaries

    def reading(day: int) -> float | None:
        if not p_by_day or day > max(p_by_day):
            return None
        # A day without activity changes nothing, so the latest p-value still holds.
        return p_by_day.get(max((d for d in p_by_day if d <= day), default=-1))

    return [Look(day, bound, reading(day)) for day, bound in zip(days, bounds, strict=True)]


def always_valid_pvalue(
    control: np.ndarray,
    treatment: np.ndarray,
    rho: float = 0.1,
) -> float:
    """mSPRT always-valid p-value for a difference in means.

    ``rho`` sets the mixing standard deviation as a fraction of the pooled
    standard deviation -- the analyst's a-priori guess at the plausible effect
    scale. It should be tuned to roughly the effect you care about: too large a
    ``rho`` (a very diffuse prior) makes the test badly under-powered because it
    hedges for enormous effects that never occur, so the default is a modest
    0.1 (effect ~= 10% of a standard deviation). The returned p-value is valid
    at ANY sample size, so you may peek continuously without inflating Type I
    error -- unlike a fixed-horizon p-value.
    """
    control = np.asarray(control, dtype=float)
    treatment = np.asarray(treatment, dtype=float)
    nc, nt = len(control), len(treatment)

    diff = treatment.mean() - control.mean()
    se2 = np.var(control, ddof=1) / nc + np.var(treatment, ddof=1) / nt
    pooled_sd = np.std(np.concatenate([control, treatment]), ddof=1)
    tau2 = (rho * pooled_sd) ** 2
    if se2 <= 0 or tau2 <= 0:
        return 1.0

    # Mixture likelihood ratio against a N(0, tau2) prior on the effect. As a logarithm,
    # because the ratio itself can be too large for a float.
    log_ratio = 0.5 * np.log(se2 / (se2 + tau2)) + diff ** 2 * tau2 / (2 * se2 * (se2 + tau2))
    return float(np.exp(-max(log_ratio, 0.0)))
