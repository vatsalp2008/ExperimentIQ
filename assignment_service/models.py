"""Pydantic models shared across the simulator, assignment logic, and (later) API."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

EventType = Literal["pageview", "click", "add_to_cart", "purchase"]
Variant = Literal["control", "treatment"]
Device = Literal["mobile", "desktop", "tablet"]
ExperimentStatus = Literal[
    "draft", "running", "stopped", "shipped", "rolled_back", "archived"
]


class Event(BaseModel):
    event_id: str
    user_id: str
    session_id: str
    event_type: EventType
    page: str | None = None
    revenue: float | None = None  # only for purchase events
    ts: datetime
    device_type: str
    country: str
    is_bot: bool = False
    received_at: datetime


class Assignment(BaseModel):
    assignment_id: str
    experiment_id: str
    user_id: str
    variant: Variant
    assigned_at: datetime
    eligibility: dict = Field(default_factory=dict)


class Experiment(BaseModel):
    experiment_id: str
    name: str
    hypothesis: str
    primary_metric: str
    guardrail_metrics: list[str] = Field(default_factory=list)
    traffic_split: float = 0.5
    start_date: datetime
    end_date: datetime
    status: ExperimentStatus = "running"


class UserCovariate(BaseModel):
    user_id: str
    pre_exp_revenue: float
    pre_exp_sessions: int
    pre_exp_purchases: int
    account_age_days: int
    country: str
    device_type: str
