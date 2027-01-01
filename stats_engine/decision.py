"""The ship decision: one rule, used by both the API and the CLI (see ADR-013).

A significant p-value is not a reason to ship. It can point the wrong way, come
from broken traffic, arrive before the experiment is big enough, or reflect a
first-week spike. This module turns the individual statistics into one of four
verdicts and keeps the reason for each check, so a reader can see *why*.

The checks run in order and the first one that settles the question wins:

1. Traffic split is wrong (SRM)            -> invalid
2. Primary metric is significantly worse   -> do_not_ship
3. Too few users for the minimum effect    -> keep_running
4. No significant gain                     -> do_not_ship
5. The gain is still fading (novelty)      -> keep_running
6. Otherwise                               -> ship

Harm is checked before sample size on purpose: waiting for more data is the wrong
response to a change that is already hurting users.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from stats_engine.hypothesis import TestResult
from stats_engine.novelty import NoveltyResult
from stats_engine.power import EffectPower
from stats_engine.srm import SRMResult

Verdict = Literal["invalid", "do_not_ship", "keep_running", "ship"]
CheckStatus = Literal["pass", "warn", "fail"]


@dataclass(frozen=True)
class Check:
    name: str            # stable identifier, e.g. "srm"
    label: str           # what a reader sees
    status: CheckStatus
    detail: str


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str
    checks: list[Check]

    @property
    def safe_to_ship(self) -> bool:
        return self.verdict == "ship"


def _p(p: float) -> str:
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def _change(test: TestResult, baseline: float) -> str:
    """'up 12.3%' / 'down 4.0%', or the raw difference if there is no baseline."""
    if test.estimate == 0:
        return "unchanged"
    direction = "up" if test.estimate > 0 else "down"
    if baseline:
        return f"{direction} {abs(test.estimate / baseline):.1%}"
    return f"{direction} by {abs(test.estimate):.4g}"


def _srm_check(srm: SRMResult) -> Check:
    return Check(
        name="srm",
        label="Traffic split",
        status="fail" if srm.is_srm else "pass",
        detail=(
            f"{srm.observed_split:.1%} of users are in treatment, "
            f"{srm.expected_split:.0%} expected ({_p(srm.p_value)})"
        ),
    )


def _primary_check(primary: TestResult, label: str, baseline: float, gain: bool) -> Check:
    return Check(
        name="primary",
        label="Primary metric",
        status="pass" if gain else "fail",
        detail=f"{label} is {_change(primary, baseline)} ({_p(primary.p_value)})",
    )


def _power_check(power: EffectPower | None, min_effect: float) -> Check:
    if power is None:
        return Check("power", "Enough users", "fail", "Not enough data to estimate power")
    detail = f"{power.achieved_power:.0%} power to detect a {min_effect:.0%} change"
    if not power.is_powered:
        detail += f"; needs about {power.required_n:,} users, has {power.current_n:,}"
    return Check("power", "Enough users", "pass" if power.is_powered else "fail", detail)


def _novelty_check(novelty: NoveltyResult | None) -> Check:
    if novelty is None:
        return Check("novelty", "Novelty", "warn", "Not enough daily data to check")
    if novelty.status == "none":
        return Check("novelty", "Novelty", "pass", "The effect is holding steady over time")
    size = (
        f"First-week effect is {novelty.decay_ratio:.1f}× the later effect"
        if novelty.decay_ratio is not None
        else "The first-week effect has disappeared"
    )
    if novelty.status == "present":
        return Check("novelty", "Novelty", "fail", f"{size} ({_p(novelty.p_value)})")
    why = f" ({_p(novelty.p_value)})" if novelty.p_value is not None else ""
    return Check("novelty", "Novelty", "warn", f"{size}, but that could be noise{why}")


def decide(
    *,
    srm: SRMResult,
    primary: TestResult,
    primary_label: str,
    baseline: float,
    min_effect: float,
    power: EffectPower | None,
    novelty: NoveltyResult | None,
    higher_is_better: bool = True,
) -> Decision:
    """Combine the individual checks into one verdict.

    ``baseline`` is the control arm's value of the primary metric and
    ``min_effect`` the smallest relative change worth detecting (0.10 = 10%).
    """
    improved = primary.estimate > 0 if higher_is_better else primary.estimate < 0
    gain = primary.significant and improved
    harm = primary.significant and not improved

    checks = [
        _srm_check(srm),
        _primary_check(primary, primary_label, baseline, gain),
        _power_check(power, min_effect),
        _novelty_check(novelty),
    ]

    def verdict(v: Verdict, reason: str) -> Decision:
        return Decision(verdict=v, reason=reason, checks=checks)

    if srm.is_srm:
        return verdict(
            "invalid",
            "The traffic split is off, so the two groups can't be compared. "
            "Fix the assignment or logging problem first.",
        )
    if harm:
        return verdict("do_not_ship", f"{primary_label} got significantly worse.")
    if power is None or not power.is_powered:
        return verdict(
            "keep_running",
            f"There aren't enough users yet to reliably detect a {min_effect:.0%} change.",
        )
    if not gain:
        return verdict(
            "do_not_ship",
            f"{primary_label} shows no significant gain, and the experiment was big "
            f"enough to detect a {min_effect:.0%} change.",
        )
    if novelty is not None and novelty.is_novelty_present:
        return verdict(
            "keep_running",
            "The effect is still fading. Run longer to see where it settles.",
        )
    return verdict("ship", f"{primary_label} improved and every check passed.")
