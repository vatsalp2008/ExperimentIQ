"""Treatment effects with a known right answer.

Real data never says what the true effect was. Simulated data can, so each scenario
states what the change does to users and which verdict the platform should reach,
given enough users. They are there to try the platform out, and to test it.
"""
from __future__ import annotations

from dataclasses import dataclass

from simulator.ecommerce_simulator import Effect
from stats_engine import metrics
from stats_engine.decision import Verdict


@dataclass(frozen=True)
class Scenario:
    name: str
    label: str
    description: str
    expected_verdict: Verdict
    effect: Effect | None = None     # None: depends on the experiment's metrics


SCENARIOS: dict[str, Scenario] = {
    s.name: s
    for s in (
        Scenario(
            "winner", "Winner", "Every metric improves and stays improved.", "ship",
            Effect(clicks=0.20, purchases=0.15, order_value=0.05, pageviews=0.04,
                   session_time=0.05, load_time=-0.05, errors=-0.20),
        ),
        Scenario(
            "no_effect", "No effect", "The change makes no difference.", "do_not_ship",
            Effect(),
        ),
        Scenario(
            "harmful", "Harmful", "Every metric gets worse.", "do_not_ship",
            Effect(clicks=-0.18, purchases=-0.15, order_value=-0.05, pageviews=-0.04,
                   session_time=-0.05, load_time=0.05, errors=0.20),
        ),
        Scenario(
            "fading", "Fading novelty",
            "A strong first week that wears off, leaving a small gain.", "keep_running",
            Effect(clicks=0.05, purchases=0.05, pageviews=0.01, session_time=0.02,
                   load_time=-0.01, errors=-0.05, novelty=12.0),
        ),
        Scenario(
            "guardrail_breach", "Guardrail breach",
            "The primary metric improves while a guardrail gets worse.", "do_not_ship",
        ),
    )
}

# The part of the simulation that moves each metric, and changes large enough to show up
# clearly in it. Order value needs the largest: spending varies the most.
_LEVERS = {
    "purchase_rate": "purchases",
    "conversion_rate": "purchases",
    "revenue": "order_value",
    "ctr": "clicks",
    "pageviews_per_session": "pageviews",
    "session_duration": "session_time",
    "error_rate": "errors",
    "load_time_p50": "load_time",
    "load_time_p95": "load_time",
}
_BETTER = {
    "purchases": 0.15, "order_value": 0.40, "clicks": 0.15, "pageviews": 0.04,
    "session_time": 0.15, "errors": -0.25, "load_time": -0.10,
}
_WORSE = {
    "purchases": -0.15, "order_value": -0.35, "clicks": -0.18, "pageviews": -0.06,
    "session_time": -0.15, "errors": 0.30, "load_time": 0.10,
}


def get(name: str) -> Scenario:
    try:
        return SCENARIOS[name]
    except KeyError:
        raise ValueError(
            f"unknown scenario '{name}'; choose from {', '.join(SCENARIOS)}"
        ) from None


def effect_for(name: str, primary: str, guardrails: list[str]) -> Effect:
    """What ``name`` does to the users of an experiment with these metrics."""
    scenario = get(name)
    if scenario.effect is not None:
        return scenario.effect

    # Guardrail breach: improve the primary metric, and harm the first guardrail that
    # can move separately.
    gains = _LEVERS[primary]
    suffers = next((_LEVERS[g] for g in guardrails if _LEVERS[g] != gains), None)
    if suffers is None:
        example = next(m for m in metrics.CATALOG if _LEVERS[m] != gains)
        raise ValueError(
            f"A guardrail breach needs a guardrail that can get worse while "
            f"{metrics.get(primary).label.lower()} improves. Add one first, for example "
            f"{metrics.get(example).label.lower()}."
        )
    return Effect(**{gains: _BETTER[gains], suffers: _WORSE[suffers]})
