import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from newtalk.api import routes, security
from newtalk.api.routes import router
from newtalk.auth.sms import ConsoleSmsProvider
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.scheduler import ring
from newtalk.telephony.provider import FakeTelephony

PHONE = "98765 43210"
PROFILE = {
    "call_name": "Asha", "interests": ["markets"], "call_time": "07:30",
    "language": "en", "timezone": "Asia/Kolkata",
}


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", None)
    monkeypatch.setattr(settings, "CALLS_ENABLED", True)
    security.login_limiter._events.clear()

    def fake(user_id, repo):
        b = repo.create_briefing("Hello. World.", 30, story_count=2, user_id=user_id)
        return {"briefing_id": b.id, "story_count": 2}

    monkeypatch.setattr(ring, "assemble_user_briefing", fake)
    # "now" inside the 07:00-21:00 call window regardless of when the suite runs
    real = ring.start_test_call
    noon = datetime.datetime(2026, 12, 8, 6, 30, tzinfo=datetime.timezone.utc)  # 12:00 IST
    monkeypatch.setattr(ring, "start_test_call", lambda uid, repo, tel, **kw: real(uid, repo, tel, now=noon, **kw))


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'r.db'}")
    r.create_tables()
    return r


@pytest.fixture
def sms():
    return ConsoleSmsProvider()


@pytest.fixture
def tel():
    return FakeTelephony()


def make_client(repo, sms, tel):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[security.get_repo] = lambda: repo
    app.dependency_overrides[routes.get_sms] = lambda: sms
    app.dependency_overrides[routes.get_telephony_dep] = lambda: tel
    return TestClient(app)


def onboard(client, sms):
    client.post("/api/auth/otp/request", json={"phone": PHONE})
    uid = client.post("/api/auth/otp/verify", json={"phone": PHONE, "code": sms.sent[-1][1]}).json()["user_id"]
    client.put("/api/me", json=PROFILE)
    client.post("/api/me/consent", json={"granted": True})
    return uid


def test_call_me_now_dials_the_users_phone(repo, sms, tel, monkeypatch):
    client = make_client(repo, sms, tel)
    onboard(client, sms)
    r = client.post("/api/me/call")
    assert r.status_code == 200 and r.json() == {"status": "dialing"}
    assert [c["to"] for c in tel.calls] == ["+919876543210"]


def test_third_call_in_a_day_is_429(repo, sms, tel):
    client = make_client(repo, sms, tel)
    onboard(client, sms)
    assert client.post("/api/me/call").status_code == 200
    assert client.post("/api/me/call").status_code == 200
    r = client.post("/api/me/call")
    assert r.status_code == 429 and len(tel.calls) == 2


def test_paused_user_gets_a_friendly_409(repo, sms, tel):
    client = make_client(repo, sms, tel)
    onboard(client, sms)
    client.post("/api/me/pause", json={"paused": True})
    r = client.post("/api/me/call")
    assert r.status_code == 409 and "paused" in r.json()["detail"].lower() and tel.calls == []


def test_expired_trial_is_403(repo, sms, tel):
    client = make_client(repo, sms, tel)
    uid = onboard(client, sms)
    past = datetime.datetime.utcnow() - datetime.timedelta(days=1)
    with repo.session_scope() as s:
        row = s.get(__import__("newtalk.db.models", fromlist=["User"]).User, uid)
        row.trial_started_at, row.trial_ends_at = past - datetime.timedelta(days=5), past
    assert client.post("/api/me/call").status_code == 403 and tel.calls == []


def test_without_a_provider_it_is_503_unless_browser_calls_are_allowed(repo, sms, monkeypatch):
    client = make_client(repo, sms, None)
    onboard(client, sms)
    monkeypatch.setattr(settings, "ALLOW_BROWSER_CALL", False)
    r = client.post("/api/me/call")
    assert r.status_code == 503 and "not enabled" in r.json()["detail"]
    monkeypatch.setattr(settings, "ALLOW_BROWSER_CALL", True)
    r = client.post("/api/me/call")
    assert r.status_code == 200 and "call_path" in r.json()
