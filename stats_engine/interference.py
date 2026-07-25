"""Interference (network effects) and cluster randomization.

Standard A/B analysis assumes SUTVA: one user's treatment doesn't affect another
user's outcome. Social/marketplace features break this — a treated user messages,
invites, or outbids a control user, so the control arm is contaminated and the
measured effect is biased. Two tools address it:

1. **Cluster randomization.** Randomize whole clusters (a friend graph community,
   a city, a household) to the same arm, so spillover stays *within* an arm
   instead of leaking across arms. The catch: the data must then be *analyzed* at
   the cluster level. Outcomes within a cluster are correlated (intra-cluster
   correlation, ICC), so a naive individual-level test underestimates the
   standard error and inflates the false-positive rate. The variance inflation is
   the **design effect**, DEFF = 1 + (m̄ − 1)·ICC. The correct analysis compares
   cluster means.

2. **Spillover detection.** For control users, test whether their outcome depends
   on their *exposure* to treatment (e.g. the fraction of their peers that were
   treated). A non-zero relationship is direct evidence of interference.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import stats

from assignment_service.hasher import assign_variant


def cluster_assign_variant(experiment_id: str, cluster_id: str, traffic_split: float = 0.5) -> str:
    """Assign an entire cluster to one variant (spillover stays within an arm)."""
    return assign_variant(experiment_id, f"cluster:{cluster_id}", traffic_split)


@dataclass
class ClusterAnalysisResult:
    naive_estimate: float
    naive_p_value: float
    cluster_estimate: float
    cluster_p_value: float
    icc: float
    design_effect: float
    n_clusters: int
    n_units: int


def _icc(outcomes: np.ndarray, cluster_ids: np.ndarray) -> tuple[float, float]:
    """Intra-cluster correlation via one-way random-effects ANOVA. Returns
    (ICC, mean cluster size)."""
    clusters = np.unique(cluster_ids)
    k = len(clusters)
    n = len(outcomes)
    grand = outcomes.mean()

    ss_between = 0.0
    ss_within = 0.0
    sizes = []
    for c in clusters:
        vals = outcomes[cluster_ids == c]
        sizes.append(len(vals))
        ss_between += len(vals) * (vals.mean() - grand) ** 2
        ss_within += np.sum((vals - vals.mean()) ** 2)

    ms_between = ss_between / (k - 1) if k > 1 else 0.0
    ms_within = ss_within / (n - k) if n > k else 0.0
    m_bar = n / k
    # Adjusted mean cluster size (equals m_bar for balanced clusters).
    denom = ms_between + (m_bar - 1) * ms_within
    icc = (ms_between - ms_within) / denom if denom > 0 else 0.0
    return float(max(icc, 0.0)), float(m_bar)


def cluster_robust_ttest(
    outcomes: np.ndarray,
    cluster_ids: np.ndarray,
    variants: np.ndarray,
    alpha: float = 0.05,
) -> ClusterAnalysisResult:
    """Compare the naive individual-level test to the correct cluster-level test
    for cluster-randomized data (each cluster belongs to one variant)."""
    outcomes = np.asarray(outcomes, dtype=float)
    cluster_ids = np.asarray(cluster_ids)
    variants = np.asarray(variants)

    is_t = variants == "treatment"
    # Naive: treat every individual as independent (WRONG under clustering).
    naive = stats.ttest_ind(outcomes[is_t], outcomes[~is_t], equal_var=False)

    # Correct: one observation per cluster (its mean); test cluster means.
    clusters = np.unique(cluster_ids)
    c_means, c_variant = [], []
    for c in clusters:
        mask = cluster_ids == c
        c_means.append(outcomes[mask].mean())
        c_variant.append("treatment" if is_t[mask][0] else "control")
    c_means = np.array(c_means)
    c_variant = np.array(c_variant)
    ct = c_variant == "treatment"
    cluster = stats.ttest_ind(c_means[ct], c_means[~ct], equal_var=False)

    icc, m_bar = _icc(outcomes, cluster_ids)
    design_effect = 1 + (m_bar - 1) * icc

    return ClusterAnalysisResult(
        naive_estimate=float(outcomes[is_t].mean() - outcomes[~is_t].mean()),
        naive_p_value=float(naive.pvalue),
        cluster_estimate=float(c_means[ct].mean() - c_means[~ct].mean()),
        cluster_p_value=float(cluster.pvalue),
        icc=icc,
        design_effect=float(design_effect),
        n_clusters=len(clusters),
        n_units=len(outcomes),
    )


@dataclass
class SpilloverResult:
    slope: float               # change in control outcome per unit treated-exposure
    p_value: float
    is_present: bool
    correlation: float


def detect_spillover(
    control_outcomes: np.ndarray,
    treated_exposure: np.ndarray,
    alpha: float = 0.05,
) -> SpilloverResult:
    """Test whether CONTROL users' outcomes depend on their exposure to treatment
    (e.g. the fraction of their peers that were treated). A significant slope is
    direct evidence of interference contaminating the control arm."""
    y = np.asarray(control_outcomes, dtype=float)
    x = np.asarray(treated_exposure, dtype=float)
    if len(y) < 3 or np.std(x) == 0:
        return SpilloverResult(0.0, 1.0, False, 0.0)

    reg = stats.linregress(x, y)
    return SpilloverResult(
        slope=float(reg.slope),
        p_value=float(reg.pvalue),
        is_present=bool(reg.pvalue < alpha),
        correlation=float(reg.rvalue),
    )
