# newtalk/tests/unit/test_entitlement.py
import datetime
from types import SimpleNamespace

from newtalk.accounts.entitlement import is_entitled, trial_state

NOW = datetime.datetime(2026, 12, 8, 6, 0, 0)


def user(plan="trial", started=None, ends=None):
    return SimpleNamespace(plan=plan, trial_started_at=started, trial_ends_at=ends)


def test_not_started_is_not_entitled():
    state = trial_state(user(), NOW)
    assert state.status == "not_started" and state.days_left == 0
    assert not is_entitled(user(), NOW)


def test_active_counts_days_up():
    u = user(started=NOW, ends=NOW + datetime.timedelta(days=5))
    state = trial_state(u, NOW)
    assert state.status == "active" and state.days_left == 5 and is_entitled(u, NOW)
    later = NOW + datetime.timedelta(days=4, hours=1)
    assert trial_state(u, later).days_left == 1


def test_expired_exactly_at_end():
    u = user(started=NOW, ends=NOW + datetime.timedelta(days=5))
    end = NOW + datetime.timedelta(days=5)
    assert trial_state(u, end).status == "expired" and not is_entitled(u, end)


def test_owner_and_paid_are_unlimited():
    for plan in ("owner", "paid"):
        assert trial_state(user(plan=plan), NOW).status == "unlimited"
        assert is_entitled(user(plan=plan), NOW)
