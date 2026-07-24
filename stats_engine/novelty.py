"""Novelty-effect detection.

Users react to anything new: a redesigned button can show +8% CTR in week 1
purely because it is unfamiliar, then decay to +2% (the true effect) by week 3
as the novelty wears off. Shipping on week-1 numbers over-states the win.

Detection: bucket the experiment into weekly windows, measure the treatment
effect (treatment metric - control metric) in each window, and check whether the
effect decays over calendar time. If the early effect is materially larger than
the stabilised late effect, novelty is present and the experiment should run long
enough for the effect to settle before a decision.

Operates on the ``metric_timeseries`` mart (daily metric per variant).
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class NoveltyResult:
    metric: str
    effect_by_week: list[float]        # treatment - control, per week
    early_effect: float                # week 0
    stabilised_effect: float           # mean of the second half of weeks
    is_novelty_present: bool
    decay_ratio: float                 # early / stabilised
    recommended_min_duration_days: int


def analyze(
    timeseries: pd.DataFrame,
    metric: str = "conversion_rate",
    date_col: str = "event_date",
    variant_col: str = "variant",
    window_days: int = 7,
    novelty_threshold: float = 1.3,
) -> NoveltyResult:
    """Detect a decaying treatment effect across weekly cohorts.

    ``novelty_threshold`` is the ratio of early-to-stabilised effect above which
    we flag novelty (1.3 = the first week's lift is >=30% larger than the settled
    lift).
    """
    df = timeseries.copy()
    df[date_col] = pd.to_datetime(df[date_col])
    start = df[date_col].min()
    df["week"] = ((df[date_col] - start).dt.days // window_days).astype(int)

    # Mean metric per variant per week, then the weekly treatment effect.
    weekly = (
        df.groupby(["week", variant_col])[metric].mean().unstack(variant_col)
    )
    weekly = weekly.dropna(subset=["control", "treatment"], how="any")
    effect_by_week = (weekly["treatment"] - weekly["control"]).tolist()

    if not effect_by_week:
        raise ValueError("no overlapping weekly data for both variants")

    early = effect_by_week[0]
    # Stabilised effect: average of the second half of the observed weeks.
    n_weeks = len(effect_by_week)
    second_half = effect_by_week[max(1, n_weeks // 2):] or effect_by_week[-1:]
    stabilised = sum(second_half) / len(second_half)

    # Guard against dividing by ~0 stabilised effect.
    if stabilised == 0:
        decay_ratio = float("inf") if early != 0 else 1.0
    else:
        decay_ratio = early / stabilised

    is_novelty = decay_ratio > novelty_threshold and early > stabilised
    # Recommend running at least until the effect has stabilised (here: until the
    # second half of the observed horizon), rounded to whole weeks.
    recommended_days = n_weeks * window_days if is_novelty else window_days

    return NoveltyResult(
        metric=metric,
        effect_by_week=effect_by_week,
        early_effect=float(early),
        stabilised_effect=float(stabilised),
        is_novelty_present=bool(is_novelty),
        decay_ratio=float(decay_ratio),
        recommended_min_duration_days=int(recommended_days),
    )
