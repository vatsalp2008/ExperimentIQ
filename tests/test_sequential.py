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


def test_planned_looks_follow_the_plan_and_not_the_data_so_far():
    """On day 9 of 21, two looks are done and three are still to come. Spreading five
    looks over the nine days so far would make today a look on every day."""
    looks = sequential.planned_looks({d: 0.001 for d in range(1, 10)}, planned_days=21)
    assert [look.day for look in looks] == [4, 8, 13, 17, 21]
    assert [look.p_value for look in looks] == [0.001, 0.001, None, None, None]
    # 0.001 is not enough on day 4, is enough on day 8, and says nothing about day 13.
    assert [look.crossed for look in looks] == [False, True, False, False, False]


def test_a_look_on_a_quiet_day_uses_the_latest_reading():
    looks = sequential.planned_looks({1: 0.9, 3: 0.5, 6: 0.01}, planned_days=10)
    assert [(look.day, look.p_value) for look in looks] == [
        (2, 0.9), (4, 0.5), (6, 0.01), (8, None), (10, None),
    ]


def test_a_short_experiment_gets_fewer_looks():
    looks = sequential.planned_looks({1: 0.5, 2: 0.04, 3: 0.03}, planned_days=3)
    assert [look.day for look in looks] == [1, 2, 3]
    assert looks[-1].boundary == sequential.obrien_fleming_boundary(3).nominal_p_boundaries[-1]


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


def test_always_valid_pvalue_of_a_huge_effect(recwarn):
    """Regression: the evidence was too large for a float, which gave a warning."""
    rng = np.random.default_rng(0)
    a = rng.normal(0, 1, 50_000)
    assert sequential.always_valid_pvalue(a, a + 1) == 0
    assert not recwarn.list


def test_always_valid_pvalue_of_no_effect_is_one():
    a = np.random.default_rng(0).normal(0, 1, 1000)
    assert sequential.always_valid_pvalue(a, a[::-1]) == 1


def test_always_valid_pvalue_detects_real_effect():
    rng = np.random.default_rng(0)
    a = rng.normal(0, 1, 5000)
    b = rng.normal(0.15, 1, 5000)
    assert sequential.always_valid_pvalue(a, b) < 0.05
