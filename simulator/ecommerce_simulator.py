"""E-commerce behaviour simulator.

Generates a realistic conversion funnel (pageview -> click -> add_to_cart ->
purchase) for a two-arm experiment, with:

* a **known treatment effect** (:class:`Effect`) on clicks, purchases, order value,
  pageviews, time spent, load times and errors; see scenarios.py for ready-made ones;
* a **novelty effect** -- in the demo the observed lift starts at ~2x the lasting
  lift on day 0 and decays to it by ~day 14 (so the novelty detector has something
  to find, and so naive week-1 conclusions would over-state the effect);
* **seasonality**: more active users on weekends, and quiet nights before busy evenings;
* **page loads** that are slower on phones and on some people's connections, and that
  sometimes fail;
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

from assignment_service.eligibility import Targeting, UserAttributes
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

# How many sessions start in each hour, from midnight on, compared with each other. None
# starts after 23:00. The longest takes 50 minutes, so none goes on past midnight.
HOURLY_TRAFFIC = [2.0, 1.2, 0.8, 0.6, 0.6, 0.9, 1.7, 2.8, 3.8, 4.6, 5.1, 5.4,
                  5.7, 5.5, 5.2, 5.2, 5.4, 5.8, 6.3, 7.0, 7.4, 6.6, 4.6]

ERROR_RATE = 0.015            # share of pages that fail to load
TYPICAL_LOAD_MS = {"desktop": 800, "tablet": 1000, "mobile": 1150}


@dataclass(frozen=True)
class Effect:
    """What the treatment changes, as relative lifts (0.10 = +10%)."""
    clicks: float = 0.0
    purchases: float = 0.0      # reaching the cart and buying move together
    order_value: float = 0.0
    pageviews: float = 0.0
    session_time: float = 0.0
    load_time: float = 0.0      # for these two, less is better
    errors: float = 0.0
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
    targeting: Targeting = Targeting()      # every simulated user satisfies these rules


def _novelty_factor(day: int, novelty: float) -> float:
    """Multiplier on the lasting treatment effect for a given day.

    Starts at ``1 + novelty`` on day 0 and decays toward 1. This inflates early
    treatment effects without changing the control arm.
    """
    return 1.0 + novelty * np.exp(-day / NOVELTY_TAU_DAYS)


def _start_times(uniform: np.ndarray) -> np.ndarray:
    """Seconds after midnight, following HOURLY_TRAFFIC, from numbers between 0 and 1."""
    share_before = np.cumsum([0, *HOURLY_TRAFFIC]) / sum(HOURLY_TRAFFIC)
    return np.interp(uniform, share_before, np.arange(len(share_before)) * 3600.0)


def build_assignments(users: pd.DataFrame, cfg: SimConfig) -> pd.DataFrame:
    """Assign every user to a variant via consistent hashing."""
    variants = [
        assign_variant(cfg.experiment_id, uid, cfg.traffic_split)
        for uid in users["user_id"]
    ]
    n = len(users)
    why = cfg.targeting.evaluate
    return pd.DataFrame(
        {
            "assignment_id": [str(uuid.uuid4()) for _ in range(n)],
            "experiment_id": cfg.experiment_id,
            "user_id": users["user_id"].to_numpy(),
            "variant": variants,
            "assigned_at": cfg.start_date,
            "eligibility": [
                json.dumps(why(UserAttributes(**user)).because)
                for user in users[list(UserAttributes.model_fields)].to_dict("records")
            ],
        }
    )


_DEMO_EXPERIMENT = {
    "name": "Checkout CTA redesign",
    "hypothesis": "A higher-contrast checkout CTA lifts purchase rate.",
    "primary_metric": "purchase_rate",
    "guardrail_metrics": ["ctr", "revenue", "error_rate", "load_time_p95"],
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
    # Everything about pages and time spent has random numbers of its own. Taking them
    # from ``rng`` would have changed every other number of the demo.
    page_rng = np.random.default_rng([cfg.seed, 1])

    variant_by_user = dict(zip(assignments["user_id"], assignments["variant"]))
    variant = users["user_id"].map(variant_by_user).to_numpy()
    is_treatment = variant == "treatment"
    affinity = users["affinity"].to_numpy()
    activity = users["activity_rate"].to_numpy()
    uids = users["user_id"].to_numpy()
    devices = users["device_type"].to_numpy()
    countries = users["country"].to_numpy()
    # People differ in how fast their connection is, how often pages fail for them, and
    # how long they stay. So one user's page loads resemble each other.
    usual_load_ms = (users["device_type"].map(TYPICAL_LOAD_MS).to_numpy()
                     * page_rng.lognormal(0, 0.35, len(users)))
    usual_error_rate = ERROR_RATE * page_rng.gamma(2.0, 0.5, len(users))
    usual_pace = page_rng.lognormal(0, 0.3, len(users))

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
        start_secs = _start_times(rng.integers(0, 20 * 3600, n_active) / (20 * 3600))

        def lifted(usual: np.ndarray, lift: float) -> np.ndarray:
            return usual[idx] * np.where(treat, 1 + lift * nf, 1.0)

        # How much longer each step of the session takes than usual.
        pace = np.clip(
            lifted(usual_pace, cfg.effect.session_time) * page_rng.lognormal(0, 0.4, n_active),
            0.2, 5.0,
        )

        frames.append(
            _expand_events(
                rng=rng,
                page_rng=page_rng,
                day_date=day_date,
                idx=idx,
                uids=uids,
                devices=devices,
                countries=countries,
                session_ids=session_ids,
                start_secs=start_secs,
                pace=pace,
                load_ms=lifted(usual_load_ms, cfg.effect.load_time),
                error_rate=lifted(usual_error_rate, cfg.effect.errors),
                n_pageviews=n_pageviews,
                reached_click=reached_click,
                reached_cart=reached_cart,
                reached_purchase=reached_purchase,
                revenue_amt=revenue_amt,
                is_bot=is_bot,
            )
        )

    events = pd.concat(frames, ignore_index=True)
    events["is_error"] = events["is_error"].astype("boolean")      # which can be missing
    return events


def _expand_events(
    *, rng, page_rng, day_date, idx, uids, devices, countries, session_ids, start_secs,
    pace, load_ms, error_rate, n_pageviews, reached_click, reached_cart,
    reached_purchase, revenue_amt, is_bot,
) -> pd.DataFrame:
    """Turn per-session funnel outcomes into individual event rows."""
    rows: list[dict] = []

    def emit(mask, event_type, step_offset_secs, revenue=None):
        """One event for every session in ``mask``, at its own pace."""
        positions = np.nonzero(mask)[0]
        failed = load_times = [None] * len(positions)
        if event_type == "pageview":
            failed = page_rng.random(len(positions)) < error_rate[positions]
            load_times = load_ms[positions] * page_rng.lognormal(0, 0.45, len(positions))
        for pos, has_failed, load_time in zip(positions, failed, load_times):
            i = idx[pos]
            seconds = start_secs[pos] + step_offset_secs * pace[pos]
            ts = day_date + timedelta(milliseconds=round(1000 * seconds))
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
                    # A page that failed never finished loading.
                    "load_time_ms": None if load_time is None or has_failed else round(load_time, 1),
                    "is_error": None if has_failed is None else bool(has_failed),
                }
            )

    # Pageviews: variable count per session, half a minute apart.
    for pv in range(int(n_pageviews.max())):
        has_pv = n_pageviews > pv
        emit(has_pv, "pageview", step_offset_secs=pv * 30)

    # Funnel steps (bots click but never cart/purchase); ordered after pageviews.
    emit(reached_click, "click", 300)
    emit(reached_cart & ~is_bot, "add_to_cart", 420)
    emit(reached_purchase & ~is_bot, "purchase", 600, revenue=revenue_amt)

    return pd.DataFrame(rows)
