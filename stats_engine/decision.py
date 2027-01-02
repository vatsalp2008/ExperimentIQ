"""The ship decision: one rule, used by both the API and the CLI (see ADR-013).

A significant p-value is not a reason to ship. It can point the wrong way, come
from broken traffic, arrive before the experiment is big enough, or reflect a
first-week spike. This module turns the individual statistics into one of four
verdicts and keeps the reason for each check, so a reader can see *why*.

The checks run in order and the first one that settles the question wins:

1. Traffic split is wrong (SRM)                     -> invalid
2. The primary or a guardrail metric got worse      -> do_not_ship
3. There is no data for a guardrail                 -> keep_running
4. Too few users for the minimum effect             -> keep_running
5. No significant gain in the primary metric        -> do_not_ship
6. The gain is still fading (novelty)               -> keep_running
7. Otherwise                                        -> ship

Harm is checked before sample size on purpose: waiting for more data is the wrong
response to a change that is already hurting users. "Worse" follows each metric's
direction: lower for purchases, higher for errors and load times.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from stats_engine.metrics import Metric, MetricResult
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


def _change(result: MetricResult) -> str:
    """'up 12.3%' / 'down 4.0%', or the raw difference if there is no baseline."""
    estimate = result.test.estimate
    if estimate == 0:
        return "unchanged"
    direction = "up" if estimate > 0 else "down"
    if result.relative_change is not None:
        return f"{direction} {abs(result.relative_change):.1%}"
    return f"{direction} by {abs(estimate):.4g}"


def _describe(result: MetricResult) -> str:
    return f"{result.metric.label} is {_change(result)} ({_p(result.adjusted_p_value)})"


def _sentence(metrics: list[Metric], rest: str) -> str:
    """'A rest', 'A and b rest', 'A, b and c rest' -- with the metrics' labels."""
    labels = [m.label.lower() for m in metrics]
    names = " and ".join(filter(None, [", ".join(labels[:-1]), labels[-1]]))
    return f"{names[0].upper()}{names[1:]} {rest}"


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


def _primary_check(primary: MetricResult) -> Check:
    return Check(
        name="primary",
        label="Primary metric",
        status="pass" if primary.change == "better" else "fail",
        detail=_describe(primary),
    )


def _guardrail_check(guardrails: list[MetricResult], without_data: list[Metric]) -> Check:
    def check(status: CheckStatus, detail: str) -> Check:
        return Check("guardrails", "Guardrails", status, detail)

    if not guardrails and not without_data:
        return check("warn", "None set for this experiment")
    worse = [g for g in guardrails if g.change == "worse"]
    if worse:
        return check("fail", "; ".join(map(_describe, worse)))
    if without_data:
        return check("fail", _sentence(without_data, "can't be checked: there is no data"))
    return check("pass", _sentence([g.metric for g in guardrails], "did not get significantly worse"))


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
    primary: MetricResult,
    guardrails: list[MetricResult],
    guardrails_without_data: list[Metric],
    min_effect: float,
    power: EffectPower | None,
    novelty: NoveltyResult | None,
) -> Decision:
    """Combine the individual checks into one verdict.

    ``min_effect`` is the smallest relative change worth detecting (0.10 = 10%).
    ``power`` and ``novelty`` are about the primary metric.
    """
    checks = [
        _srm_check(srm),
        _primary_check(primary),
        _guardrail_check(guardrails, guardrails_without_data),
        _power_check(power, min_effect),
        _novelty_check(novelty),
    ]
    label = primary.metric.label

    def verdict(v: Verdict, reason: str) -> Decision:
        return Decision(verdict=v, reason=reason, checks=checks)

    if srm.is_srm:
        return verdict(
            "invalid",
            "The traffic split is off, so the two groups can't be compared. "
            "Fix the assignment or logging problem first.",
        )
    if primary.change == "worse":
        return verdict("do_not_ship", f"{label} got significantly worse.")
    broken = [g.metric for g in guardrails if g.change == "worse"]
    if broken:
        return verdict(
            "do_not_ship",
            _sentence(broken, "got significantly worse, and a guardrail must not."),
        )
    if guardrails_without_data:
        return verdict(
            "keep_running",
            "Nobody knows yet whether every guardrail held. "
            + _sentence(guardrails_without_data, "can't be checked without data."),
        )
    if power is None or not power.is_powered:
        return verdict(
            "keep_running",
            f"There aren't enough users yet to reliably detect a {min_effect:.0%} change.",
        )
    if primary.change == "none":
        return verdict(
            "do_not_ship",
            f"{label} shows no significant improvement, and the experiment was "
            f"big enough to detect a {min_effect:.0%} change.",
        )
    if novelty is not None and novelty.is_novelty_present:
        return verdict(
            "keep_running",
            "The effect is still fading. Run longer to see where it settles.",
        )
    return verdict("ship", f"{label} improved and every check passed.")
