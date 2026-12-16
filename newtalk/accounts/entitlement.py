from __future__ import annotations

import datetime
import math
from dataclasses import dataclass


@dataclass(frozen=True)
class TrialState:
    status: str
    ends_at: datetime.datetime | None
    days_left: int


def trial_state(user, now: datetime.datetime) -> TrialState:
    if user.plan in ("owner", "paid"):
        return TrialState("unlimited", None, 0)
    if user.trial_started_at is None or user.trial_ends_at is None:
        return TrialState("not_started", None, 0)
    if now >= user.trial_ends_at:
        return TrialState("expired", user.trial_ends_at, 0)
    days_left = math.ceil((user.trial_ends_at - now).total_seconds() / 86400)
    return TrialState("active", user.trial_ends_at, days_left)


def is_entitled(user, now: datetime.datetime) -> bool:
    return trial_state(user, now).status in ("active", "unlimited")
