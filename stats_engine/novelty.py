"""Novelty-effect detection.

Users react to anything new: a redesigned button can show +8% CTR in week 1
purely because it is unfamiliar, then decay to +2% (the true effect) by week 3
as the novelty wears off. Shipping on week-1 numbers over-states the win.

Detection: bucket the experiment into weekly windows, measure the treatment
effect (treatment metric - control metric) in each window, and check whether the
effect decays over calendar time. Two conditions must BOTH hold:

1. **Size** -- the first week's improvement is at least 30% larger than the settled
   one (the later half of the weeks).
2. **Significance** -- a one-sided Welch test on the daily effects says the decline
   is unlikely to be noise.

The second condition matters. Weekly effects are noisy, and the size rule on its
own flags "novelty" about a third of the time when the effect never changed.
When only the size rule holds the result is ``possible``: worth showing, not
strong enough to hold up a decision.

Operates on the ``metric_timeseries`` mart (daily metric per variant).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import pandas as pd
from scipy import stats

NoveltyStatus = Literal["none", "possible", "present"]

# Fewer daily effects than this in either window is too few to test.
_MIN_DAYS_PER_WINDOW = 3


@dataclass
class NoveltyResult:
    metric: str
    effect_by_week: list[float]        # treatment - control, per week
    early_effect: float                # week 0
    stabilised_effect: float           # mean of the second half of weeks
    status: NoveltyStatus
    decay_ratio: float | None          # early / stabilised; None if nothing is left
    p_value: float | None              # of the drop; None if no drop or too few days
    recommended_min_duration_days: int

    @property
    def is_novelty_present(self) -> bool:
        return self.status == "present"


def analyze(
    timeseries: pd.DataFrame,
    metric: str = "conversion_rate",
    date_col: str = "event_date",
    variant_col: str = "variant",
    lower_is_better: bool = False,
    window_days: int = 7,
    novelty_threshold: float = 1.3,
    alpha: float = 0.05,
) -> NoveltyResult:
    """Detect a decaying treatment effect across weekly cohorts.

    ``novelty_threshold`` is the ratio of early-to-stabilised effect above which
    the drop is big enough to matter (1.3 = the first week's lift is >=30% larger
    than the settled lift). ``alpha`` is the significance level for calling that
    drop real. Effects are reported as they are, but only an improvement can fade:
    with ``lower_is_better`` that is a negative effect.
    """
    df = timeseries.copy()
    df[date_col] = pd.to_datetime(df[date_col])
    start = df[date_col].min()

    # Daily treatment effect, then averaged within each week.
    daily = df.pivot_table(index=date_col, columns=variant_col, values=metric)
    daily = daily.reindex(columns=["control", "treatment"]).dropna()
    if daily.empty:
        raise ValueError("no overlapping weekly data for both variants")
    effect = daily["treatment"] - daily["control"]
    week = (effect.index - start).days // window_days
    weekly = effect.groupby(week).mean()
    effect_by_week = weekly.tolist()

    early = effect_by_week[0]
    # Stabilised effect: average of the second half of the observed weeks.
    n_weeks = len(effect_by_week)
    late_weeks = weekly.index[max(1, n_weeks // 2):]
    if len(late_weeks) == 0:           # a single week has nothing to compare with
        late_weeks = weekly.index[-1:]
    stabilised = float(weekly.loc[late_weeks].mean())

    # Size: did an improvement shrink materially (or vanish altogether)?
    sign = -1 if lower_is_better else 1
    shrank = n_weeks > 1 and sign * early > novelty_threshold * max(sign * stabilised, 0.0)

    # Significance: is that drop more than day-to-day noise?
    status: NoveltyStatus = "none"
    p_value = None
    if shrank:
        status = "possible"
        early_days = sign * effect[week == weekly.index[0]]
        late_days = sign * effect[week.isin(late_weeks)]
        if min(len(early_days), len(late_days)) >= _MIN_DAYS_PER_WINDOW:
            p_value = float(stats.ttest_ind(
                early_days, late_days, equal_var=False, alternative="greater"
            ).pvalue)
            if p_value < alpha:
                status = "present"

    return NoveltyResult(
        metric=metric,
        effect_by_week=effect_by_week,
        early_effect=float(early),
        stabilised_effect=stabilised,
        status=status,
        decay_ratio=float(early / stabilised) if sign * stabilised > 0 else None,
        p_value=p_value,
        # If it is still fading, the settled level has not been seen yet.
        recommended_min_duration_days=(
            (n_weeks + 1) * window_days if status == "present" else window_days
        ),
    )
