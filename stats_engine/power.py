"""Power analysis and sample-size calculation for two-proportion experiments.

Why this matters: an underpowered test cannot detect the effect you care about,
so a non-significant result tells you nothing (you can't distinguish "no effect"
from "not enough data"). Computing the required sample size BEFORE launching --
and monitoring whether you are on track -- is the single most-skipped step in
industry A/B testing.

Sample-size formula (two independent proportions, Fleiss):

    n_per_group = ( z_{1-α/2} * sqrt(2 * p̄(1-p̄))
                    + z_{1-β} * sqrt(p1(1-p1) + p2(1-p2)) )^2  /  (p2 - p1)^2

where p1 = baseline, p2 = p1 + mde, p̄ = (p1+p2)/2.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from scipy.stats import norm


@dataclass
class SampleSizeResult:
    n_per_variant: int
    total_n: int
    baseline_rate: float
    mde: float
    alpha: float
    power: float
    estimated_days_to_significance: float | None = None


@dataclass
class EffectPower:
    """Can the data collected so far detect the smallest effect we care about?"""
    min_effect: float        # absolute difference between the arms
    achieved_power: float
    target_power: float
    is_powered: bool
    current_n: int           # analyzed users, both arms together
    required_n: int          # users needed for target_power at the same split


@dataclass
class PowerCheckResult:
    current_n: int
    required_n_per_variant: int
    achieved_power: float
    on_track: bool
    fraction_complete: float


def _z(alpha: float, power: float, two_sided: bool) -> tuple[float, float]:
    z_alpha = norm.ppf(1 - alpha / 2) if two_sided else norm.ppf(1 - alpha)
    z_beta = norm.ppf(power)
    return z_alpha, z_beta


def calculate_sample_size(
    baseline_rate: float,
    mde: float,
    alpha: float = 0.05,
    power: float = 0.80,
    test_type: str = "two_sided",
    daily_traffic_per_variant: int | None = None,
) -> SampleSizeResult:
    """Required sample size per variant to detect an absolute lift of ``mde``."""
    if not 0 < baseline_rate < 1:
        raise ValueError("baseline_rate must be in (0, 1)")
    if mde <= 0:
        raise ValueError("mde must be positive (absolute lift in the rate)")
    p1 = baseline_rate
    p2 = baseline_rate + mde
    if not 0 < p2 < 1:
        raise ValueError("baseline_rate + mde must be in (0, 1)")

    two_sided = test_type == "two_sided"
    z_alpha, z_beta = _z(alpha, power, two_sided)
    p_bar = (p1 + p2) / 2

    numerator = (
        z_alpha * math.sqrt(2 * p_bar * (1 - p_bar))
        + z_beta * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))
    ) ** 2
    n = math.ceil(numerator / (mde ** 2))

    days = None
    if daily_traffic_per_variant:
        days = n / daily_traffic_per_variant

    return SampleSizeResult(
        n_per_variant=n,
        total_n=2 * n,
        baseline_rate=p1,
        mde=mde,
        alpha=alpha,
        power=power,
        estimated_days_to_significance=days,
    )


def achieved_power(
    n_per_variant: int,
    baseline_rate: float,
    mde: float,
    alpha: float = 0.05,
    test_type: str = "two_sided",
) -> float:
    """Statistical power at a given per-variant sample size.

    Inverse of :func:`calculate_sample_size`; used both for runtime monitoring
    and as an internal consistency check (round-tripping the sample size should
    recover approximately the target power).
    """
    p1 = baseline_rate
    p2 = baseline_rate + mde
    two_sided = test_type == "two_sided"
    z_alpha = norm.ppf(1 - alpha / 2) if two_sided else norm.ppf(1 - alpha)
    p_bar = (p1 + p2) / 2

    se_null = math.sqrt(2 * p_bar * (1 - p_bar) / n_per_variant)
    se_alt = math.sqrt((p1 * (1 - p1) + p2 * (1 - p2)) / n_per_variant)
    # Power = P(reject | alternative true).
    z = (abs(mde) - z_alpha * se_null) / se_alt
    return float(norm.cdf(z))


def runtime_power_check(
    current_n_per_variant: int,
    baseline_rate: float,
    mde: float,
    alpha: float = 0.05,
    target_power: float = 0.80,
) -> PowerCheckResult:
    """Are we on track to hit the required sample size / power?"""
    required = calculate_sample_size(baseline_rate, mde, alpha, target_power)
    ach = achieved_power(max(current_n_per_variant, 1), baseline_rate, mde, alpha)
    return PowerCheckResult(
        current_n=current_n_per_variant,
        required_n_per_variant=required.n_per_variant,
        achieved_power=ach,
        on_track=current_n_per_variant >= required.n_per_variant,
        fraction_complete=current_n_per_variant / required.n_per_variant,
    )


def power_to_detect(
    min_effect: float,
    std_err: float,
    current_n: int,
    alpha: float = 0.05,
    target_power: float = 0.80,
) -> EffectPower:
    """Power to detect ``min_effect`` given the standard error of the estimate.

    Working from the standard error makes this metric-agnostic: it is the same
    calculation for a mean (Welch), a CUPED-adjusted mean, or a ratio (delta
    method), and it is correct for any traffic split.

    ``min_effect`` must be chosen BEFORE looking at the result. Plugging in the
    observed effect instead gives "observed power", which is just the p-value in
    disguise and says nothing about whether the experiment was big enough.
    """
    if min_effect <= 0:
        raise ValueError("min_effect must be positive")
    if std_err <= 0:
        raise ValueError("std_err must be positive")
    z_alpha, z_beta = _z(alpha, target_power, two_sided=True)
    z = min_effect / std_err
    achieved = float(norm.cdf(z - z_alpha) + norm.cdf(-z - z_alpha))
    # The standard error shrinks with sqrt(n), so the required n scales with the
    # square of how much smaller it has to get.
    required = math.ceil(current_n * ((z_alpha + z_beta) * std_err / min_effect) ** 2)
    return EffectPower(
        min_effect=float(min_effect),
        achieved_power=achieved,
        target_power=target_power,
        is_powered=current_n >= required,
        current_n=int(current_n),
        required_n=required,
    )
