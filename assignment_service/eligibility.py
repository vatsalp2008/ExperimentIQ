"""Experiment eligibility rules.

A user is assigned only if they satisfy the experiment's targeting rules.
Recording *why* a user was eligible (the returned dict) is important for
debugging assignment and for later SRM investigations.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class EligibilityRules:
    """Targeting rules for an experiment. All rules are AND-ed together."""

    countries: list[str] | None = None        # allow-list of country codes
    devices: list[str] | None = None           # allow-list of device types
    new_users_only: bool = False               # account_age_days must be 0
    max_account_age_days: int | None = None    # e.g. onboarding experiments

    def evaluate(self, user: "UserContext") -> "EligibilityResult":
        reasons: dict[str, bool] = {}

        if self.countries is not None:
            reasons["country_ok"] = user.country in self.countries
        if self.devices is not None:
            reasons["device_ok"] = user.device_type in self.devices
        if self.new_users_only:
            reasons["is_new_user"] = user.account_age_days == 0
        if self.max_account_age_days is not None:
            reasons["within_max_age"] = user.account_age_days <= self.max_account_age_days

        eligible = all(reasons.values()) if reasons else True
        return EligibilityResult(eligible=eligible, reasons=reasons)


@dataclass
class UserContext:
    """Minimal user attributes needed to evaluate eligibility."""

    user_id: str
    country: str
    device_type: str
    account_age_days: int


@dataclass
class EligibilityResult:
    eligible: bool
    reasons: dict[str, bool] = field(default_factory=dict)
