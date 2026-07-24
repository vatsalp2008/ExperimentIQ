"""Power / sample-size tests: internal round-trip + statsmodels sanity check."""
import math

from statsmodels.stats.power import NormalIndPower
from statsmodels.stats.proportion import proportion_effectsize

from stats_engine import power


def test_sample_size_roundtrips_to_target_power():
    res = power.calculate_sample_size(baseline_rate=0.05, mde=0.01, alpha=0.05, power=0.80)
    ach = power.achieved_power(res.n_per_variant, 0.05, 0.01, alpha=0.05)
    # At exactly the required n, achieved power should be ~ the target.
    assert abs(ach - 0.80) < 0.02


def test_sample_size_monotonic_in_mde():
    small = power.calculate_sample_size(0.05, 0.005)
    large = power.calculate_sample_size(0.05, 0.02)
    # A smaller effect requires a larger sample.
    assert small.n_per_variant > large.n_per_variant


def test_sample_size_in_ballpark_of_statsmodels():
    res = power.calculate_sample_size(0.05, 0.01, alpha=0.05, power=0.80)
    h = proportion_effectsize(0.06, 0.05)
    n_sm = NormalIndPower().solve_power(
        effect_size=h, alpha=0.05, power=0.80, ratio=1.0, alternative="two-sided"
    )
    # Different effect-size parameterisation, so allow 15% divergence.
    assert 0.85 < res.n_per_variant / n_sm < 1.15


def test_runtime_power_check_flags_underpowered():
    res = power.calculate_sample_size(0.05, 0.01)
    check = power.runtime_power_check(res.n_per_variant // 4, 0.05, 0.01)
    assert not check.on_track
    assert check.fraction_complete < 0.3
    assert check.achieved_power < 0.80
