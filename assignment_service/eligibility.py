"""Targeting rules: who can take part in an experiment?

A user has to satisfy all of them. What decided it is kept with the assignment, because
"why is this user in here?" is the first question when the groups look wrong.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from assignment_service.models import Device


def _country_code(text: str) -> str:
    code = text.strip().upper()
    if not re.fullmatch("[A-Z]{2}", code):
        raise ValueError(f"'{text}' is no country code; use two letters, such as US")
    return code


def _each_once(values: list[str] | None) -> list[str] | None:
    """In alphabetical order, so that the same rules always look the same."""
    return values and sorted(set(values))


class UserAttributes(BaseModel):
    """What rules can ask about a user. None: unknown."""
    country: Annotated[str, AfterValidator(lambda s: s.strip().upper())] | None = None
    device_type: Annotated[str, AfterValidator(lambda s: s.strip().lower())] | None = None
    account_age_days: int | None = Field(default=None, ge=0)


@dataclass(frozen=True)
class Eligibility:
    eligible: bool | None                       # None: it depends on something unknown
    because: dict[str, str | int | bool | None]     # the user's attributes that decide it


class Targeting(BaseModel):
    """The rules of one experiment. None: no limit."""
    # A misspelled rule has to be an error. Ignoring it would let everybody in.
    model_config = ConfigDict(extra="forbid", frozen=True)

    countries: Annotated[
        list[Annotated[str, AfterValidator(_country_code)]] | None, AfterValidator(_each_once)
    ] = Field(default=None, min_length=1)
    devices: Annotated[list[Device] | None, AfterValidator(_each_once)] = Field(
        default=None, min_length=1)
    max_account_age_days: int | None = Field(default=None, ge=0)     # 0: new users only

    def evaluate(self, user: UserAttributes) -> Eligibility:
        """One broken rule is enough to say no, even if other attributes are unknown."""
        fits = {}
        if self.countries is not None:
            fits["country"] = user.country in self.countries
        if self.devices is not None:
            fits["device_type"] = user.device_type in self.devices
        if self.max_account_age_days is not None:
            fits["account_age_days"] = (user.account_age_days or 0) <= self.max_account_age_days

        asked = {name: getattr(user, name) for name in fits}
        unknown = {name: None for name, value in asked.items() if value is None}
        broken = {name: asked[name] for name, ok in fits.items() if not ok and name not in unknown}
        if broken:
            return Eligibility(False, broken)
        if unknown:
            return Eligibility(None, unknown)
        return Eligibility(True, asked or {"all_users": True})

    def to_json(self) -> str | None:
        """For the warehouse, where no rules are NULL."""
        rules = self.model_dump(exclude_none=True)
        return json.dumps(rules, sort_keys=True) if rules else None

    @classmethod
    def from_json(cls, text: str | None) -> Targeting:
        return cls.model_validate_json(text) if text else cls()
