"""E-commerce behaviour simulator.

Generates a realistic conversion funnel (pageview -> click -> add_to_cart ->
purchase) for a two-arm experiment, with:

* a **known treatment effect** (:class:`Effect`) on clicks, purchases, order value
  and pageviews; see scenarios.py for ready-made ones;
* a **novelty effect** -- in the demo the observed lift starts at ~2x the lasting
  lift on day 0 and decays to it by ~day 14 (so the novelty detector has something
  to find, and so naive week-1 conclusions would over-state the effect);
* **weekend seasonality** (more active users on weekends);
* **bot traffic** (~2% of user-days, filtered out in dbt staging);
* **late-arriving events** (a small fraction land >24h after their event time,
  for the late-arrival diagnostic).

Funnel nesting trick: for each active session we draw ONE uniform u ~ U(0,1) and
say the user reached a stage iff ``u < p_stage``. Because
``p_purchase < p_cart < p_click``, this yields a properly nested funnel
(purchase implies cart implies click) whose marginal stage rates equal exactly
the configured probabilities.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from assignment_service.hasher import assign_variant
from config import DEFAULT_MIN_EFFECT

# Behaviour without treatment: the probability that a session reaches each funnel
# stage, and the average order value (from the project spec).
FUNNEL_RATES = {"click": 0.12, "cart": 0.08, "purchase": 0.03}
AVG_ORDER_VALUE = 45.00
EXTRA_PAGEVIEWS = 1.5         # average per session, after the first one

BOT_RATE = 0.02
LATE_ARRIVAL_RATE = 0.03      # fraction of events that arrive >24h late
NOVELTY_TAU_DAYS = 4.5        # decay constant; ~day14 novelty ~= 1.04
WEEKEND_BOOST = 1.25


@dataclass(frozen=True)
class Effect:
    """What the treatment changes, as relative lifts (0.10 = +10%)."""
    clicks: float = 0.0
    purchases: float = 0.0      # reaching the cart and buying move together
    order_value: float = 0.0
    pageviews: float = 0.0
    # Extra lift on day 0, as a multiple of the lasting one, fading to about 5% of
    # that by day 14. Order value has none: novelty changes what people try, not
    # what things cost.
    novelty: float = 0.0


# The demo: clicks go from 12% to 13.4% of sessions, purchases from 3% to 3.3%, and
# an average order from $45 to $47.25. Detectable but realistic.
DEMO_EFFECT = Effect(clicks=0.134 / 0.12 - 1, purchases=0.10, order_value=0.05, novelty=1.0)


@dataclass
class SimConfig:
    experiment_id: str = "exp_001"
    n_users: int = 20_000
    n_days: int = 21
    traffic_split: float = 0.5
    # tz-naive UTC: keeps cast-to-date deterministic across session timezones.
    start_date: datetime = datetime(2026, 6, 1)
    seed: int = 123
    effect: Effect = DEMO_EFFECT


def _novelty_factor(day: int, novelty: float) -> float:
    """Multiplier on the lasting treatment effect for a given day.

    Starts at ``1 + novelty`` on day 0 and decays toward 1. This inflates early
    treatment effects without changing the control arm.
    """
    return 1.0 + novelty * np.exp(-day / NOVELTY_TAU_DAYS)


def build_assignments(users: pd.DataFrame, cfg: SimConfig) -> pd.DataFrame:
    """Assign every user to a variant via consistent hashing."""
    variants = [
        assign_variant(cfg.experiment_id, uid, cfg.traffic_split)
        for uid in users["user_id"]
    ]
    n = len(users)
    return pd.DataFrame(
        {
            "assignment_id": [str(uuid.uuid4()) for _ in range(n)],
            "experiment_id": cfg.experiment_id,
            "user_id": users["user_id"].to_numpy(),
            "variant": variants,
            "assigned_at": cfg.start_date,
            "eligibility": json.dumps({"all_users": True}),
        }
    )


_DEMO_EXPERIMENT = {
    "name": "Checkout CTA redesign",
    "hypothesis": "A higher-contrast checkout CTA lifts purchase rate.",
    "primary_metric": "purchase_rate",
    "guardrail_metrics": ["ctr", "revenue"],
    "min_effect": DEFAULT_MIN_EFFECT,
    "status": "running",
}


def build_experiment_row(cfg: SimConfig) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "experiment_id": cfg.experiment_id,
                **_DEMO_EXPERIMENT,
                "traffic_split": cfg.traffic_split,
                "start_date": cfg.start_date,
                "end_date": cfg.start_date + timedelta(days=cfg.n_days),
            }
        ]
    )


def build_experiment_version_row(cfg: SimConfig) -> pd.DataFrame:
    """Seed version 1 of the demo experiment in the registry history."""
    from registry import config_hash

    e = _DEMO_EXPERIMENT
    return pd.DataFrame(
        [
            {
                "experiment_id": cfg.experiment_id,
                "version": 1,
                "name": e["name"],
                "hypothesis": e["hypothesis"],
                "primary_metric": e["primary_metric"],
                "guardrail_metrics": e["guardrail_metrics"],
                "traffic_split": cfg.traffic_split,
                "min_effect": e["min_effect"],
                "status": e["status"],
                "config_hash": config_hash(
                    e["name"], e["hypothesis"], e["primary_metric"],
                    e["guardrail_metrics"], cfg.traffic_split, e["min_effect"],
                    e["status"],
                ),
                "created_at": cfg.start_date,
            }
        ]
    )


def generate_events(
    users: pd.DataFrame, assignments: pd.DataFrame, cfg: SimConfig
) -> pd.DataFrame:
    """Generate the full event log across all simulated days."""
    rng = np.random.default_rng(cfg.seed)

    variant_by_user = dict(zip(assignments["user_id"], assignments["variant"]))
    variant = users["user_id"].map(variant_by_user).to_numpy()
    is_treatment = variant == "treatment"
    affinity = users["affinity"].to_numpy()
    activity = users["activity_rate"].to_numpy()
    uids = users["user_id"].to_numpy()
    devices = users["device_type"].to_numpy()
    countries = users["country"].to_numpy()

    frames: list[pd.DataFrame] = []

    for day in range(cfg.n_days):
        day_date = cfg.start_date + timedelta(days=day)
        is_weekend = day_date.weekday() >= 5
        active_p = np.clip(activity * (WEEKEND_BOOST if is_weekend else 1.0), 0, 1)
        active = rng.random(len(users)) < active_p
        if not active.any():
            continue

        idx = np.nonzero(active)[0]
        n_active = idx.size

        # Per-stage probabilities: control baseline; treatment gets the true lift
        # scaled by the (decaying) novelty factor; the whole thing scaled by a
        # per-user engagement factor derived from the latent affinity. Because
        # affinity also drives the pre-experiment covariate, this heterogeneity
        # is what gives CUPED real signal to remove (high-value users both
        # convert more and spent more before the experiment).
        nf = _novelty_factor(day, cfg.effect.novelty)
        treat = is_treatment[idx]
        engagement = np.clip(affinity[idx], 0.4, 2.2)  # scaling preserves funnel order

        def stage_prob(stage: str, lift: float) -> np.ndarray:
            base = np.full(n_active, FUNNEL_RATES[stage])
            base[treat] *= 1 + lift * nf
            return np.clip(base * engagement, 0.0, 1.0)

        p_click = stage_prob("click", cfg.effect.clicks)
        p_cart = stage_prob("cart", cfg.effect.purchases)
        p_purchase = stage_prob("purchase", cfg.effect.purchases)

        # One uniform per session -> nested funnel.
        u = rng.random(n_active)
        reached_click = u < p_click
        reached_cart = u < p_cart
        reached_purchase = u < p_purchase

        # Revenue only on purchase; scales with affinity -> correlates with the
        # pre-experiment covariate (gives CUPED signal).
        base_aov = np.where(treat, AVG_ORDER_VALUE * (1 + cfg.effect.order_value),
                            AVG_ORDER_VALUE)
        revenue_amt = np.round(
            base_aov * affinity[idx] * rng.lognormal(0, 0.25, n_active), 2
        )

        is_bot = rng.random(n_active) < BOT_RATE
        # The lift applies to all pageviews; the first one of a session is a given.
        extra = np.full(n_active, EXTRA_PAGEVIEWS)
        extra[treat] += cfg.effect.pageviews * nf * (1 + EXTRA_PAGEVIEWS)
        n_pageviews = 1 + rng.poisson(np.clip(extra, 0.0, None))
        n_pageviews[is_bot] += rng.poisson(8, is_bot.sum())  # bots hammer pages

        session_ids = np.array([f"{uids[i]}_{day}" for i in idx])
        # Session start jittered within the day.
        start_secs = rng.integers(0, 20 * 3600, n_active)

        frames.append(
            _expand_events(
                rng=rng,
                day_date=day_date,
                idx=idx,
                uids=uids,
                devices=devices,
                countries=countries,
                session_ids=session_ids,
                start_secs=start_secs,
                n_pageviews=n_pageviews,
                reached_click=reached_click,
                reached_cart=reached_cart,
                reached_purchase=reached_purchase,
                revenue_amt=revenue_amt,
                is_bot=is_bot,
            )
        )

    events = pd.concat(frames, ignore_index=True)
    return events


def _expand_events(
    *, rng, day_date, idx, uids, devices, countries, session_ids, start_secs,
    n_pageviews, reached_click, reached_cart, reached_purchase, revenue_amt, is_bot,
) -> pd.DataFrame:
    """Turn per-session funnel outcomes into individual event rows."""
    rows: list[dict] = []

    def emit(mask_or_all, event_type, step_offset_secs, revenue=None):
        positions = np.nonzero(mask_or_all)[0] if mask_or_all is not True else range(len(idx))
        for pos in positions:
            i = idx[pos]
            ts = day_date + timedelta(seconds=int(start_secs[pos]) + step_offset_secs)
            # Late arrivals: most events land within minutes; a few land >24h late.
            if rng.random() < LATE_ARRIVAL_RATE:
                received = ts + timedelta(hours=int(rng.integers(25, 72)))
            else:
                received = ts + timedelta(seconds=int(rng.integers(1, 120)))
            rows.append(
                {
                    "event_id": str(uuid.uuid4()),
                    "user_id": uids[i],
                    "session_id": session_ids[pos],
                    "event_type": event_type,
                    "page": f"/{event_type}",
                    "revenue": None if revenue is None else float(revenue[pos]),
                    "ts": ts,
                    "device_type": devices[i],
                    "country": countries[i],
                    "is_bot": bool(is_bot[pos]),
                    "received_at": received,
                }
            )

    # Pageviews: variable count per session, staggered a few minutes apart.
    for pv in range(int(n_pageviews.max())):
        has_pv = n_pageviews > pv
        emit(has_pv, "pageview", step_offset_secs=pv * 30)

    # Funnel steps (bots click but never cart/purchase); ordered after pageviews.
    emit(reached_click, "click", 300)
    emit(reached_cart & ~is_bot, "add_to_cart", 420)
    emit(reached_purchase & ~is_bot, "purchase", 600, revenue=revenue_amt)

    return pd.DataFrame(rows)
