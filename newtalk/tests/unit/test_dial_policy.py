import datetime
from types import SimpleNamespace

import pytest

from newtalk.telephony.dial_policy import can_dial

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 8, 2, 0, tzinfo=UTC)  # 07:30 IST


def user(**kw):
    base = dict(
        phone_e164="+919876543210",
        phone_verified_at=datetime.datetime(2026, 12, 1),
        plan="trial",
        trial_started_at=datetime.datetime(2026, 12, 7),
        trial_ends_at=datetime.datetime(2026, 12, 12),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def profile(**kw):
    base = dict(
        consented_at=datetime.datetime(2026, 12, 7), paused=0, timezone="Asia/Kolkata"
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_all_conditions_met():
    assert can_dial(user(), profile(), NOW).ok


@pytest.mark.parametrize(
    "u, p, kwargs, reason",
    [
        (user(), profile(), {"calls_enabled": False}, "kill_switch"),
        (user(), None, {}, "no_profile"),
        (user(phone_e164=None), profile(), {}, "no_phone"),
        (user(phone_verified_at=None), profile(), {}, "unverified"),
        (user(), profile(consented_at=None), {}, "no_consent"),
        (user(), profile(paused=1), {}, "paused"),
        (
            user(trial_ends_at=datetime.datetime(2026, 12, 8, 1, 0)),
            profile(),
            {},
            "not_entitled",
        ),
        (
            user(trial_started_at=None, trial_ends_at=None),
            profile(),
            {},
            "not_entitled",
        ),
    ],
)
def test_each_condition_blocks(u, p, kwargs, reason):
    decision = can_dial(u, p, NOW, **kwargs)
    assert not decision.ok and decision.reason == reason


def test_call_window_is_local_time_and_can_be_skipped_for_preassembly():
    early = datetime.datetime(2026, 12, 7, 23, 45, tzinfo=UTC)  # 05:15 IST
    assert can_dial(user(), profile(), early).reason == "outside_window"
    assert can_dial(user(), profile(), early, check_window=False).ok
    late = datetime.datetime(2026, 12, 8, 15, 30, tzinfo=UTC)  # 21:00 IST exactly
    assert can_dial(user(), profile(), late).reason == "outside_window"
    edge = datetime.datetime(2026, 12, 8, 1, 30, tzinfo=UTC)  # 07:00 IST exactly
    assert can_dial(user(), profile(), edge).ok


def test_owner_plan_never_needs_a_trial():
    assert can_dial(
        user(plan="owner", trial_started_at=None, trial_ends_at=None), profile(), NOW
    ).ok
