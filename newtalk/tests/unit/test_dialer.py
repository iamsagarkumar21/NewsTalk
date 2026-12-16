import datetime
from zoneinfo import ZoneInfo

import pytest

from newtalk.auth.sms import ConsoleSmsProvider
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.scheduler import ring
from newtalk.telephony.provider import FakeTelephony, TelephonyError

IST = ZoneInfo("Asia/Kolkata")
UTC = datetime.timezone.utc
DAY = datetime.date(2026, 12, 8)


def at(hour, minute, day=DAY):
    return datetime.datetime(
        day.year, day.month, day.day, hour, minute, tzinfo=IST
    ).astimezone(UTC)


def fake_assemble(user_id, repo):
    b = repo.create_briefing("script", 120, story_count=3, user_id=user_id)
    return {"briefing_id": b.id, "story_count": 3}


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "MAX_DAILY_CALL_MINUTES", 10_000)


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'd.db'}")
    r.create_tables()
    return r


def make_user(
    repo,
    phone="+919876543210",
    call_time="07:30",
    consent=True,
    verified=True,
    trial=True,
):
    user, _ = repo.get_or_create_phone_user(phone, datetime.datetime(2026, 12, 1))
    if not verified:
        with repo.session_scope() as s:
            s.get(type(user), user.id).phone_verified_at = None
    repo.upsert_profile(
        user.id,
        call_name="Asha",
        interests=["tech"],
        language="en",
        call_time=call_time,
        timezone="Asia/Kolkata",
    )
    if consent:
        repo.set_consent(user.id, True)
    if trial:
        repo.start_trial(user.id, datetime.datetime(2026, 12, 7), 5, f"h-{phone}")
    return user


def run(repo, now, tel, sms=None, **kw):
    return ring.tick(
        repo,
        now=now,
        telephony=tel,
        sms=sms or ConsoleSmsProvider(),
        assemble=fake_assemble,
        **kw,
    )


def test_assembles_ten_minutes_early_and_dials_exactly_once_at_the_time(repo):
    user, tel = make_user(repo), FakeTelephony()
    s = run(repo, at(7, 20), tel)
    assert s["assembled"] == 1 and tel.calls == []
    s = run(repo, at(7, 30), tel)
    assert (
        s["dialed"] == 1
        and len(tel.calls) == 1
        and tel.calls[0]["to"] == "+919876543210"
    )
    for minute in (31, 32, 33):  # duplicate ticks / restarts
        run(repo, at(7, minute), tel)
    assert len(tel.calls) == 1
    attempt = repo.get_call_attempt(user.id, DAY, "scheduled")
    assert attempt.status == "dialing" and attempt.provider_call_id == "CA-fake-1"


def test_never_dials_unsafe_users(repo):
    tel = FakeTelephony()
    make_user(repo, "+919876500001", verified=False)
    make_user(repo, "+919876500002", consent=False)
    make_user(repo, "+919876500003", trial=False)
    paused = make_user(repo, "+919876500004")
    repo.set_paused(paused.id, True)
    for minute in (20, 25, 30, 31):
        run(repo, at(7, minute), tel)
    assert tel.calls == []


def test_outside_call_window_is_skipped(repo):
    user, tel = make_user(repo, call_time="06:00"), FakeTelephony()
    run(repo, at(5, 50), tel)
    run(repo, at(6, 0), tel)
    assert tel.calls == []
    assert repo.get_call_attempt(user.id, DAY, "scheduled").status == "skipped"


def test_kill_switch_stops_dialing_but_not_the_app(repo):
    make_user(repo)
    tel = FakeTelephony()
    run(repo, at(7, 20), tel, calls_enabled=False)
    run(repo, at(7, 30), tel, calls_enabled=False)
    assert tel.calls == []


def test_retryable_error_is_retried_on_the_next_tick_nonretryable_is_final(repo):
    user, tel = make_user(repo), FakeTelephony()
    run(repo, at(7, 20), tel)
    tel.fail_next = TelephonyError("down", retryable=True)
    run(repo, at(7, 30), tel)
    assert (
        tel.calls == []
        and repo.get_call_attempt(user.id, DAY, "scheduled").status == "ready"
    )
    run(repo, at(7, 31), tel)
    assert len(tel.calls) == 1

    other = make_user(repo, "+919876511111", call_time="07:40")
    run(repo, at(7, 30), tel)
    tel.fail_next = TelephonyError("bad number", retryable=False)
    run(repo, at(7, 40), tel)
    run(repo, at(7, 41), tel)
    assert repo.get_call_attempt(other.id, DAY, "scheduled").status == "failed"
    assert [
        c["to"] for c in tel.calls if c["to"] == "+919876511111"
    ] == []  # never retried


def test_unanswered_call_retries_once_then_sends_one_sms(repo):
    user, tel, sms = make_user(repo), FakeTelephony(), ConsoleSmsProvider()
    run(repo, at(7, 20), tel, sms)
    run(repo, at(7, 30), tel, sms)
    attempt = repo.get_call_attempt(user.id, DAY, "scheduled")
    repo.update_call_attempt(
        attempt.id, status="missed", ended_at=at(7, 31).replace(tzinfo=None)
    )
    run(repo, at(7, 35), tel, sms)
    assert len(tel.calls) == 1, "retry waits the full 10 minutes"
    s = run(repo, at(7, 42), tel, sms)
    assert s["retried"] == 1 and len(tel.calls) == 2
    retry = repo.get_call_attempt(user.id, DAY, "retry")
    repo.update_call_attempt(retry.id, status="missed")
    s = run(repo, at(7, 55), tel, sms)
    assert s["sms"] == 1 and [n[1] for n in sms.notices] == ["missed_call"]
    for minute in (56, 57, 58):
        run(repo, at(7, minute), tel, sms)
    assert len(tel.calls) == 2 and len(sms.notices) == 1


def test_no_callback_for_three_minutes_counts_as_missed(repo):
    user, tel = make_user(repo), FakeTelephony()
    run(repo, at(7, 20), tel)
    run(repo, at(7, 30), tel)
    run(repo, at(7, 34), tel)
    assert repo.get_call_attempt(user.id, DAY, "scheduled").status == "missed"


def test_test_call_dials_and_is_capped_per_day(repo):
    user, tel = make_user(repo), FakeTelephony()
    now = at(7, 5)
    first = ring.start_test_call(user.id, repo, tel, assemble=fake_assemble, now=now)
    assert first["status"] == "dialing" and len(tel.calls) == 1
    ring.start_test_call(user.id, repo, tel, assemble=fake_assemble, now=now)
    third = ring.start_test_call(user.id, repo, tel, assemble=fake_assemble, now=now)
    assert "error" in third and len(tel.calls) == 2


def test_test_call_respects_can_dial(repo):
    user, tel = make_user(repo, verified=False), FakeTelephony()
    result = ring.start_test_call(
        user.id, repo, tel, assemble=fake_assemble, now=at(7, 5)
    )
    assert "error" in result and tel.calls == []


def test_without_a_telephony_provider_briefings_are_assembled_but_nobody_is_dialed(
    repo,
):
    user = make_user(repo)
    s = ring.tick(repo, now=at(7, 30), telephony=None, sms=None, assemble=fake_assemble)
    assert s["assembled"] == 1 and s["dialed"] == 0
    assert repo.get_call_attempt(user.id, DAY, "scheduled").status == "ready"
