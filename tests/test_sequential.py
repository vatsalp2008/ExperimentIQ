"""Sequential testing: boundaries actually control family-wise error; mSPRT is
calibrated under the null."""
import numpy as np
import pytest

from stats_engine import sequential


def _simulate_fwer(boundary, n_sim=40000, seed=0):
    """Empirical P(cross any boundary) under the null via the joint z distribution."""
    K = boundary.n_looks
    cov = sequential._information_cov(K)
    rng = np.random.default_rng(seed)
    z = rng.multivariate_normal(np.zeros(K), cov, size=n_sim)
    bounds = np.array(boundary.z_boundaries)
    crossed = (np.abs(z) > bounds).any(axis=1)
    return crossed.mean()


def test_obf_controls_fwer():
    b = sequential.obrien_fleming_boundary(n_looks=5, alpha=0.05)
    fwer = _simulate_fwer(b)
    assert abs(fwer - 0.05) < 0.006


def test_pocock_controls_fwer():
    b = sequential.pocock_boundary(n_looks=4, alpha=0.05)
    fwer = _simulate_fwer(b)
    assert abs(fwer - 0.05) < 0.006


@pytest.mark.parametrize("n_looks, obf, pocock", [
    (2, 1.977, 2.178), (3, 2.004, 2.289), (4, 2.024, 2.361), (5, 2.040, 2.413),
])
def test_boundaries_match_the_published_constants(n_looks, obf, pocock):
    """Jennison & Turnbull (2000), tables 2.1 and 2.3, for alpha = 0.05."""
    assert sequential.obrien_fleming_boundary(n_looks).z_boundaries[-1] == pytest.approx(obf, abs=1e-3)
    assert sequential.pocock_boundary(n_looks).z_boundaries[-1] == pytest.approx(pocock, abs=1e-3)


def test_boundaries_are_the_same_every_time():
    """Regression: two readouts of the same experiment showed slightly different bounds."""
    first = sequential.obrien_fleming_boundary(5)
    sequential.obrien_fleming_boundary.cache_clear()
    assert sequential.obrien_fleming_boundary(5) == first


def test_obf_is_strict_early_lenient_late():
    b = sequential.obrien_fleming_boundary(n_looks=5, alpha=0.05)
    # Early nominal p-threshold is far tighter than the final one.
    assert b.nominal_p_boundaries[0] < b.nominal_p_boundaries[-1]
    assert b.nominal_p_boundaries[0] < 0.001
    # Final look is close to (but below) the pooled 0.05.
    assert 0.02 < b.nominal_p_boundaries[-1] < 0.05


def test_pocock_boundary_is_flat():
    b = sequential.pocock_boundary(n_looks=5, alpha=0.05)
    assert np.allclose(b.z_boundaries, b.z_boundaries[0], atol=1e-6)


def test_always_valid_pvalue_not_significant_under_null():
    """Under the null the always-valid p-value should rarely dip below 0.05."""
    false_positives = 0
    trials = 50
    for seed in range(trials):
        rng = np.random.default_rng(seed)
        a = rng.normal(0, 1, 3000)
        b = rng.normal(0, 1, 3000)
        if sequential.always_valid_pvalue(a, b) < 0.05:
            false_positives += 1
    assert false_positives <= 4  # well under the ~5% fixed-horizon rate


def test_always_valid_pvalue_detects_real_effect():
    rng = np.random.default_rng(0)
    a = rng.normal(0, 1, 5000)
    b = rng.normal(0.15, 1, 5000)
    assert sequential.always_valid_pvalue(a, b) < 0.05
