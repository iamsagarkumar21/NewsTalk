from __future__ import annotations

import datetime
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from newtalk.accounts.entitlement import is_entitled
from newtalk.config.product import CALL_WINDOW_END, CALL_WINDOW_START


@dataclass(frozen=True)
class DialDecision:
    ok: bool
    reason: str = ""


def _t(text: str) -> datetime.time:
    hour, minute = text.split(":")
    return datetime.time(int(hour), int(minute))


def can_dial(
    user,
    profile,
    now: datetime.datetime,
    *,
    calls_enabled: bool = True,
    check_window: bool = True,
) -> DialDecision:
    """The single gate to a ringing phone. Reasons are evaluated in this exact order."""
    if not calls_enabled:
        return DialDecision(False, "kill_switch")
    if profile is None or user is None:
        return DialDecision(False, "no_profile")
    if not user.phone_e164:
        return DialDecision(False, "no_phone")
    if user.phone_verified_at is None:
        return DialDecision(False, "unverified")
    if not profile.consented_at:
        return DialDecision(False, "no_consent")
    if profile.paused:
        return DialDecision(False, "paused")
    if not is_entitled(
        user, now.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    ):
        return DialDecision(False, "not_entitled")
    if check_window:
        local = now.astimezone(ZoneInfo(profile.timezone)).time()
        if not (_t(CALL_WINDOW_START) <= local < _t(CALL_WINDOW_END)):
            return DialDecision(False, "outside_window")
    return DialDecision(True, "")
