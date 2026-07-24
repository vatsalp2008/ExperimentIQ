"""Multiple-testing correction.

Testing many metrics at α = 0.05 each inflates the chance of a false positive:
with 10 independent metrics the probability of at least one spurious "win" is
~40%. Which correction to use depends on what you are controlling:

* **Bonferroni** -- controls the family-wise error rate (FWER); very
  conservative. Use for guardrail metrics where any false alarm is expensive.
* **Holm-Bonferroni** -- also controls FWER but is a uniformly more powerful
  step-down procedure; strictly dominates Bonferroni.
* **Benjamini-Hochberg** -- controls the false discovery rate (FDR); much more
  powerful. Use for exploratory / secondary metrics where a few false positives
  among many discoveries is tolerable.

Each function returns a :class:`CorrectionResult` with per-test reject flags (in
the original input order) and adjusted p-values. Validated against
``statsmodels.stats.multitest.multipletests`` in tests.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class CorrectionResult:
    method: str
    reject: list[bool]
    adjusted_p_values: list[float]
    alpha: float


def _result(method: str, reject, adjusted, alpha: float) -> CorrectionResult:
    # Cast out of numpy so the result is JSON/Pydantic serializable.
    return CorrectionResult(
        method=method,
        reject=[bool(x) for x in reject],
        adjusted_p_values=[float(x) for x in adjusted],
        alpha=alpha,
    )


def bonferroni(p_values: list[float], alpha: float = 0.05) -> CorrectionResult:
    p = np.asarray(p_values, dtype=float)
    m = len(p)
    adjusted = np.minimum(p * m, 1.0)
    return _result("bonferroni", adjusted < alpha, adjusted, alpha)


def holm(p_values: list[float], alpha: float = 0.05) -> CorrectionResult:
    p = np.asarray(p_values, dtype=float)
    m = len(p)
    order = np.argsort(p)
    # Step-down: adjusted_(i) = max so far of (m - i) * p_(i), then clamp to 1.
    adj_sorted = np.empty(m)
    running_max = 0.0
    for i, idx in enumerate(order):
        val = (m - i) * p[idx]
        running_max = max(running_max, val)
        adj_sorted[i] = min(running_max, 1.0)
    adjusted = np.empty(m)
    adjusted[order] = adj_sorted
    return _result("holm", adjusted < alpha, adjusted, alpha)


def benjamini_hochberg(p_values: list[float], alpha: float = 0.05) -> CorrectionResult:
    p = np.asarray(p_values, dtype=float)
    m = len(p)
    order = np.argsort(p)
    ranks = np.arange(1, m + 1)
    # BH adjusted p-values: enforce monotonicity from the largest p downward.
    adj_sorted = p[order] * m / ranks
    adj_sorted = np.minimum.accumulate(adj_sorted[::-1])[::-1]
    adj_sorted = np.minimum(adj_sorted, 1.0)
    adjusted = np.empty(m)
    adjusted[order] = adj_sorted
    return _result("benjamini_hochberg", adjusted < alpha, adjusted, alpha)
