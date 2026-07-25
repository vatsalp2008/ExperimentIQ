"""Interference: cluster-level analysis is calibrated where the naive test is not;
the spillover detector fires only when treatment leaks into control."""
import numpy as np

from stats_engine import interference


def _clustered_trial(rng, n_clusters=40, m=40, sigma_u=1.0, sigma_e=1.0, effect=0.0):
    """Cluster-randomized data with a cluster random effect (=> ICC > 0)."""
    cluster_ids = np.repeat(np.arange(n_clusters), m)
    variants = np.where(np.repeat(np.arange(n_clusters) % 2 == 0, m), "treatment", "control")
    u = rng.normal(0, sigma_u, n_clusters)                 # cluster effects
    outcomes = u[cluster_ids] + rng.normal(0, sigma_e, n_clusters * m)
    outcomes += np.where(variants == "treatment", effect, 0.0)
    return outcomes, cluster_ids, variants


def test_naive_test_is_anticonservative_cluster_test_is_calibrated():
    naive_fp = cluster_fp = 0
    trials = 150
    for s in range(trials):
        rng = np.random.default_rng(s)
        outcomes, cids, variants = _clustered_trial(rng, effect=0.0)  # NO true effect
        res = interference.cluster_robust_ttest(outcomes, cids, variants)
        naive_fp += res.naive_p_value < 0.05
        cluster_fp += res.cluster_p_value < 0.05
    naive_rate = naive_fp / trials
    cluster_rate = cluster_fp / trials
    # Ignoring clustering wildly inflates false positives; the cluster test is ~5%.
    assert naive_rate > 0.20
    assert cluster_rate < 0.12


def test_detects_clustering_via_design_effect():
    rng = np.random.default_rng(0)
    outcomes, cids, variants = _clustered_trial(rng, sigma_u=1.0, sigma_e=1.0)
    res = interference.cluster_robust_ttest(outcomes, cids, variants)
    assert res.icc > 0.3           # strong intra-cluster correlation present
    assert res.design_effect > 5   # variance heavily inflated by clustering


def test_cluster_test_detects_a_real_effect():
    rng = np.random.default_rng(3)
    outcomes, cids, variants = _clustered_trial(rng, n_clusters=60, effect=1.2)
    res = interference.cluster_robust_ttest(outcomes, cids, variants)
    assert res.cluster_p_value < 0.05
    assert res.cluster_estimate > 0


def test_cluster_assignment_is_whole_cluster():
    # Every member of a cluster gets the same variant.
    v = [interference.cluster_assign_variant("exp", "c_42") for _ in range(5)]
    assert len(set(v)) == 1


def test_spillover_detected_when_present():
    rng = np.random.default_rng(1)
    exposure = rng.uniform(0, 1, 2000)          # fraction of treated peers
    outcome = 5 + 2.0 * exposure + rng.normal(0, 1, 2000)
    res = interference.detect_spillover(outcome, exposure)
    assert res.is_present
    assert abs(res.slope - 2.0) < 0.3
    assert res.correlation > 0


def test_no_spillover_under_null():
    fp = 0
    for s in range(40):
        rng = np.random.default_rng(s)
        exposure = rng.uniform(0, 1, 1500)
        outcome = 5 + rng.normal(0, 1, 1500)    # independent of exposure
        if interference.detect_spillover(outcome, exposure).is_present:
            fp += 1
    assert fp <= 5
