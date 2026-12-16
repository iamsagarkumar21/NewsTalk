import datetime

import pytest

from newtalk.auth.sms import ConsoleSmsProvider
from newtalk.db.repository import NewTalkRepository
from newtalk.scheduler import ring

NOW = datetime.datetime(2026, 12, 12, 6, 0, tzinfo=datetime.timezone.utc)
NAIVE = NOW.replace(tzinfo=None)


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 't.db'}")
    r.create_tables()
    return r


def user(repo, phone, started, days=5, plan=None, verified=True):
    u, _ = repo.get_or_create_phone_user(phone, datetime.datetime(2026, 12, 1))
    repo.upsert_profile(u.id, call_name="Asha", interests=["tech"], language="en", call_time="07:30")
    with repo.session_scope() as s:
        row = s.get(type(u), u.id)
        row.trial_started_at, row.trial_ends_at = started, started + datetime.timedelta(days=days)
        if plan:
            row.plan = plan
        if not verified:
            row.phone_verified_at = None
    return u


def test_one_notice_per_expired_trial_across_repeated_ticks(repo):
    user(repo, "+919876500001", NAIVE - datetime.timedelta(days=6))
    sms = ConsoleSmsProvider()
    for _ in range(3):
        ring.notify_trial_ended(repo, sms, NOW)
    assert [n[1] for n in sms.notices] == ["trial_ended"] and sms.notices[0][2] == {"name": "Asha"}


def test_active_owner_paid_and_unverified_are_never_notified(repo):
    user(repo, "+919876500001", NAIVE - datetime.timedelta(days=1))  # still active
    user(repo, "+919876500002", NAIVE - datetime.timedelta(days=9), plan="owner")
    user(repo, "+919876500003", NAIVE - datetime.timedelta(days=9), plan="paid")
    user(repo, "+919876500004", NAIVE - datetime.timedelta(days=9), verified=False)
    sms = ConsoleSmsProvider()
    assert ring.notify_trial_ended(repo, sms, NOW) == 0 and sms.notices == []


def test_ledger_blocked_signup_with_zero_length_trial_is_not_notified(repo):
    user(repo, "+919876500001", NAIVE - datetime.timedelta(days=2), days=0)
    sms = ConsoleSmsProvider()
    assert ring.notify_trial_ended(repo, sms, NOW) == 0


def test_a_failing_sms_is_not_retried(repo):
    user(repo, "+919876500001", NAIVE - datetime.timedelta(days=6))

    class Broken(ConsoleSmsProvider):
        def send_notice(self, *a, **k):
            raise RuntimeError("down")

    ring.notify_trial_ended(repo, Broken(), NOW)
    good = ConsoleSmsProvider()
    assert ring.notify_trial_ended(repo, good, NOW) == 0


def test_tick_sends_the_notice_once(repo):
    user(repo, "+919876500001", NAIVE - datetime.timedelta(days=6))
    sms = ConsoleSmsProvider()
    ring.tick(repo, now=NOW, telephony=None, sms=sms)
    ring.tick(repo, now=NOW, telephony=None, sms=sms)
    assert len(sms.notices) == 1
