"""Sample Ratio Mismatch (SRM) detection.

If you configured a 50/50 split but observe 52/48, that mismatch is almost never
random noise at experiment scale -- it signals a bug in assignment, logging, or
the data pipeline (e.g. treatment users crashing before their events log, a
broken filter, a redirect that drops a variant). Crucially, SRM means the two
arms are no longer comparable, so ANY statistical result is untrustworthy.

For this reason SRM is treated as a HARD BLOCK (see ADR-007): a failed SRM check
invalidates the experiment regardless of how good the primary metric looks. The
threshold is strict (α = 0.01) because a false SRM alarm is cheap (re-run the
check) but missing a real pipeline bug is expensive (ship a wrong decision).

Test: chi-square goodness-of-fit of observed counts vs. the configured split.
"""
from __future__ import annotations

from dataclasses import dataclass

from scipy.stats import chi2 as chi2_dist


@dataclass
class SRMResult:
    is_srm: bool
    chi2_stat: float
    p_value: float
    observed_split: float      # observed fraction in treatment
    expected_split: float
    control_n: int
    treatment_n: int
    alpha: float


def check(
    control_n: int,
    treatment_n: int,
    expected_split: float = 0.5,
    alpha: float = 0.01,
) -> SRMResult:
    """Chi-square SRM check. ``expected_split`` is the configured treatment fraction."""
    total = control_n + treatment_n
    if total == 0:
        raise ValueError("no assignments to check")

    exp_treatment = total * expected_split
    exp_control = total * (1 - expected_split)
    if exp_treatment <= 0 or exp_control <= 0:
        raise ValueError("expected_split must be strictly between 0 and 1")

    chi2 = (
        (treatment_n - exp_treatment) ** 2 / exp_treatment
        + (control_n - exp_control) ** 2 / exp_control
    )
    p_value = float(chi2_dist.sf(chi2, df=1))

    return SRMResult(
        is_srm=p_value < alpha,
        chi2_stat=float(chi2),
        p_value=p_value,
        observed_split=treatment_n / total,
        expected_split=expected_split,
        control_n=control_n,
        treatment_n=treatment_n,
        alpha=alpha,
    )
