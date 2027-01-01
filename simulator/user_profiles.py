"""Stable synthetic user profiles.

Each user has a latent ``affinity`` (log-normal) that drives BOTH their
pre-experiment behaviour and their post-experiment behaviour. This shared latent
factor is what creates the correlation between the pre-experiment covariate and
the post-experiment metric that CUPED exploits to reduce variance. Without it,
CUPED would have nothing to work with.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

COUNTRIES = ["US", "GB", "CA", "DE", "FR", "IN", "BR", "AU"]
COUNTRY_WEIGHTS = [0.35, 0.12, 0.08, 0.10, 0.08, 0.12, 0.08, 0.07]
DEVICES = ["mobile", "desktop", "tablet"]
DEVICE_WEIGHTS = [0.58, 0.34, 0.08]


def generate_users(n_users: int, seed: int = 42, prefix: str = "user") -> pd.DataFrame:
    """Return a DataFrame of ``n_users`` stable user profiles.

    ``prefix`` keeps the users of different experiments apart.

    Columns:
        user_id, country, device_type, account_age_days,
        affinity        -- latent spend propensity (mean ~1.0)
        activity_rate   -- daily probability the user is active
    """
    rng = np.random.default_rng(seed)

    user_ids = [f"{prefix}_{i:07d}" for i in range(n_users)]
    country = rng.choice(COUNTRIES, size=n_users, p=COUNTRY_WEIGHTS)
    device = rng.choice(DEVICES, size=n_users, p=DEVICE_WEIGHTS)

    # A mix of brand-new users (age 0) and tenured users; supports new-user targeting.
    account_age_days = rng.integers(0, 730, size=n_users)
    account_age_days[rng.random(n_users) < 0.15] = 0  # ~15% brand-new

    # Latent affinity: log-normal, centred near 1.0, heavy right tail (whales).
    affinity = rng.lognormal(mean=0.0, sigma=0.6, size=n_users)

    # Daily activity probability, correlated with affinity but bounded.
    activity_rate = np.clip(0.15 + 0.10 * (affinity - 1.0), 0.03, 0.6)

    return pd.DataFrame(
        {
            "user_id": user_ids,
            "country": country,
            "device_type": device,
            "account_age_days": account_age_days,
            "affinity": affinity,
            "activity_rate": activity_rate,
        }
    )


def generate_covariates(users: pd.DataFrame, seed: int = 7) -> pd.DataFrame:
    """Pre-experiment covariates for the 14 days before the experiment.

    Driven by the same latent ``affinity`` as post-experiment behaviour, giving
    ``pre_exp_revenue`` a strong (but not perfect) correlation with post-experiment
    revenue -- the signal CUPED uses.
    """
    rng = np.random.default_rng(seed)
    n = len(users)
    affinity = users["affinity"].to_numpy()

    pre_exp_sessions = rng.poisson(affinity * 6.0).astype(int)
    pre_exp_purchases = rng.poisson(affinity * 0.9).astype(int)
    # Revenue scales with purchases and affinity, plus noise.
    pre_exp_revenue = np.round(
        pre_exp_purchases * (40.0 * affinity + rng.normal(0, 8, n)), 2
    )
    pre_exp_revenue = np.clip(pre_exp_revenue, 0.0, None)

    return pd.DataFrame(
        {
            "user_id": users["user_id"].to_numpy(),
            "pre_exp_revenue": pre_exp_revenue,
            "pre_exp_sessions": pre_exp_sessions,
            "pre_exp_purchases": pre_exp_purchases,
            "account_age_days": users["account_age_days"].to_numpy(),
            "country": users["country"].to_numpy(),
            "device_type": users["device_type"].to_numpy(),
        }
    )
