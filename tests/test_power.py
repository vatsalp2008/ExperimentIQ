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


def test_power_to_detect_agrees_with_the_sample_size_formula():
    # At the n the two-proportion formula asks for, the standard-error version
    # should also report ~80% power.
    base, mde = 0.05, 0.01
    n = power.calculate_sample_size(base, mde).n_per_variant
    se = math.sqrt(base * (1 - base) / n + (base + mde) * (1 - base - mde) / n)
    res = power.power_to_detect(mde, se, current_n=2 * n)
    assert abs(res.achieved_power - 0.80) < 0.02
    assert 0.97 < res.required_n / (2 * n) < 1.03


def test_power_to_detect_required_n_hits_the_target():
    res = power.power_to_detect(min_effect=1.0, std_err=0.5, current_n=1_000)
    assert not res.is_powered
    # Growing to required_n shrinks the standard error by sqrt(n) -> 80% power.
    se_at_required = 0.5 * math.sqrt(1_000 / res.required_n)
    again = power.power_to_detect(1.0, se_at_required, current_n=res.required_n)
    assert abs(again.achieved_power - 0.80) < 0.005
