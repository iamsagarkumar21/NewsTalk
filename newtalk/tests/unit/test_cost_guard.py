import pytest

from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.scheduler import ring
from newtalk.telephony.provider import FakeTelephony
from newtalk.tests.unit.test_dialer import DAY, at, fake_assemble, make_user, run


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "CALLS_ENABLED", True)
    monkeypatch.setattr(ring, "_budget_warned", set())


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'c.db'}")
    r.create_tables()
    return r


def test_daily_minute_budget_stops_new_dials(repo, monkeypatch):
    monkeypatch.setattr(settings, "MAX_DAILY_CALL_MINUTES", 5)
    first = make_user(repo, "+919876500001")
    tel = FakeTelephony()
    run(repo, at(7, 20), tel)
    run(repo, at(7, 30), tel)
    attempt = repo.get_call_attempt(first.id, DAY, "scheduled")
    repo.update_call_attempt(attempt.id, status="completed", duration_s=6 * 60)
    second = make_user(repo, "+919876500002", call_time="07:40")
    run(repo, at(7, 30), tel)
    s = run(repo, at(7, 40), tel)
    assert len(tel.calls) == 1 and s["deferred"] >= 1
    assert (
        repo.get_call_attempt(second.id, DAY, "scheduled").status == "ready"
    )  # not lost, just deferred


def test_budget_is_summed_per_local_day(repo):
    user = make_user(repo)
    a = repo.claim_call_slot(user.id, DAY, "scheduled")
    repo.update_call_attempt(a.id, duration_s=90)
    b = repo.claim_call_slot(user.id, DAY, "retry")
    repo.update_call_attempt(b.id, duration_s=30)
    assert repo.daily_call_minutes(DAY) == 2.0
    assert repo.daily_call_minutes(DAY.replace(day=9)) == 0.0


def test_test_calls_also_respect_the_budget(repo, monkeypatch):
    monkeypatch.setattr(settings, "MAX_DAILY_CALL_MINUTES", 1)
    user, tel = make_user(repo), FakeTelephony()
    a = repo.claim_call_slot(user.id, DAY, "scheduled")
    repo.update_call_attempt(a.id, duration_s=120)
    result = ring.start_test_call(
        user.id, repo, tel, assemble=fake_assemble, now=at(7, 5)
    )
    assert "error" in result and tel.calls == []
