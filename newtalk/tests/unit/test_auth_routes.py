import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from newtalk.api import routes, security
from newtalk.api.routes import router
from newtalk.auth.sms import ConsoleSmsProvider
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository

PHONE = "98765 43210"
E164 = "+919876543210"
PROFILE = {
    "call_name": "Asha", "interests": ["markets"], "call_time": "07:30",
    "language": "hinglish", "timezone": "Asia/Kolkata",
}


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "PHONE_HASH_PEPPER", None)
    security.login_limiter._events.clear()


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'a.db'}")
    r.create_tables()
    return r


@pytest.fixture
def sms():
    return ConsoleSmsProvider()


@pytest.fixture
def client(repo, sms):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[security.get_repo] = lambda: repo
    app.dependency_overrides[routes.get_sms] = lambda: sms
    return TestClient(app)


def sign_in(client, sms):
    assert client.post("/api/auth/otp/request", json={"phone": PHONE}).status_code == 200
    r = client.post("/api/auth/otp/verify", json={"phone": PHONE, "code": sms.sent[-1][1]})
    assert r.status_code == 200, r.text
    return r.json()


def test_full_signup_flow_and_trial_starts_on_consent(client, sms, repo):
    first = sign_in(client, sms)
    assert first["is_new"] is True and first["onboarding_complete"] is False
    me = client.get("/api/me").json()
    assert me["phone_masked"] == "+91 ••••• ••210"
    assert me["trial"]["status"] == "not_started" and me["entitled"] is False
    assert "telegram_linked" not in me

    assert client.put("/api/me", json=PROFILE).status_code == 200
    assert client.post("/api/me/consent", json={"granted": True}).status_code == 200
    me = client.get("/api/me").json()
    assert me["trial"]["status"] == "active" and me["trial"]["days_left"] == 5
    assert me["entitled"] is True and me["onboarding_complete"] is True


def test_returning_user_is_not_new(client, sms, repo):
    first = sign_in(client, sms)
    client.delete("/api/session")
    with repo.session_scope() as s:  # skip the resend cooldown; it is covered in test_otp.py
        s.execute(text("DELETE FROM otp_challenges"))
    second = sign_in(client, sms)
    assert first["user_id"] == second["user_id"] and second["is_new"] is False


def test_request_inside_cooldown_is_429_with_retry_after(client, sms):
    assert client.post("/api/auth/otp/request", json={"phone": PHONE}).status_code == 200
    r = client.post("/api/auth/otp/request", json={"phone": PHONE})
    assert r.status_code == 429 and "retry-after" in {k.lower() for k in r.headers}


def test_invalid_phone_is_422_with_friendly_message(client):
    r = client.post("/api/auth/otp/request", json={"phone": "12345"})
    assert r.status_code == 422 and "valid" in r.json()["detail"]


def test_wrong_code_is_400_with_code(client, sms):
    client.post("/api/auth/otp/request", json={"phone": PHONE})
    wrong = "000000" if sms.sent[-1][1] != "000000" else "111111"
    r = client.post("/api/auth/otp/verify", json={"phone": PHONE, "code": wrong})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "invalid"


def test_sms_outage_is_502(client, monkeypatch):
    class Down:
        def send_otp(self, phone, code):
            from newtalk.auth.sms import SmsError
            raise SmsError("down")

    client.app.dependency_overrides[routes.get_sms] = lambda: Down()
    assert client.post("/api/auth/otp/request", json={"phone": PHONE}).status_code == 502


def test_deleted_account_cannot_restart_trial(client, sms, repo):
    sign_in(client, sms)
    client.put("/api/me", json=PROFILE)
    client.post("/api/me/consent", json={"granted": True})
    assert client.request("DELETE", "/api/me", json={"confirm": True}).status_code == 200

    # sign up again with the same number (skip cooldown by clearing the table)
    with repo.session_scope() as s:
        s.execute(text("DELETE FROM otp_challenges"))
    sign_in(client, sms)
    client.put("/api/me", json=PROFILE)
    client.post("/api/me/consent", json={"granted": True})
    me = client.get("/api/me").json()
    assert me["trial"]["status"] == "expired" and me["entitled"] is False


def test_invite_login_can_be_disabled(client, repo, monkeypatch):
    code = repo.create_invite_code().code
    assert client.post("/api/session", json={"code": code}).status_code == 200
    monkeypatch.setattr(settings, "ALLOW_INVITE_LOGIN", False)
    assert client.post("/api/session", json={"code": code}).status_code == 404


# --- entitlement on /me/call ---

def _set_trial(repo, user_id, **fields):
    with repo.session_scope() as s:
        from newtalk.db.models import User
        user = s.get(User, user_id)
        for k, v in fields.items():
            setattr(user, k, v)


@pytest.fixture
def stub_assemble(monkeypatch):
    from newtalk.scheduler import ring

    def fake(user_id, repo):
        b = repo.create_briefing("Hello. World.", 30, story_count=2, user_id=user_id)
        return {"briefing_id": b.id, "story_count": 2}

    monkeypatch.setattr(ring, "assemble_user_briefing", fake)
    monkeypatch.setattr(settings, "ALLOW_BROWSER_CALL", True)  # legacy browser flow is dev-only


def _onboard(client, sms):
    uid = sign_in(client, sms)["user_id"]
    assert client.put("/api/me", json=PROFILE).status_code == 200
    assert client.post("/api/me/consent", json={"granted": True}).status_code == 200
    return uid


def test_call_me_now_allowed_during_active_trial(client, sms, stub_assemble):
    _onboard(client, sms)
    assert client.post("/api/me/call").status_code == 200


def test_call_me_now_blocked_when_trial_expired(client, sms, repo, stub_assemble):
    uid = _onboard(client, sms)
    past = datetime.datetime.utcnow() - datetime.timedelta(days=1)
    _set_trial(repo, uid, trial_started_at=past - datetime.timedelta(days=5), trial_ends_at=past)
    r = client.post("/api/me/call")
    assert r.status_code == 403 and r.json()["detail"]
    assert repo.list_call_attempts(uid, limit=5) == []  # no slot was claimed


def test_call_me_now_blocked_when_trial_not_started(client, sms, repo, stub_assemble):
    uid = sign_in(client, sms)["user_id"]
    client.put("/api/me", json=PROFILE)
    assert client.post("/api/me/call").status_code == 403


def test_call_me_now_allowed_for_owner(client, repo, stub_assemble):
    code = repo.create_invite_code().code
    client.post("/api/session", json={"code": code})
    client.put("/api/me", json=PROFILE)
    client.post("/api/me/consent", json={"granted": True})
    assert client.post("/api/me/call").status_code == 200


# --- client IP ---

def _req(headers, client=("9.9.9.9", 1234)):
    from starlette.requests import Request
    scope = {"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    scope["client"] = client
    return Request(scope)


def test_client_ip_prefers_cf_connecting_ip():
    req = _req({"CF-Connecting-IP": "1.1.1.1", "X-Forwarded-For": "6.6.6.6, 2.2.2.2"})
    assert routes._client_ip(req) == "1.1.1.1"


def test_client_ip_uses_rightmost_forwarded_entry():
    assert routes._client_ip(_req({"X-Forwarded-For": "6.6.6.6, 2.2.2.2"})) == "2.2.2.2"


def test_client_ip_falls_back_to_socket_peer():
    assert routes._client_ip(_req({})) == "9.9.9.9"
    assert routes._client_ip(_req({}, client=None)) == "unknown"


def test_invite_login_limiter_uses_proxy_aware_ip(client, repo, monkeypatch):
    keys = []
    monkeypatch.setattr(security.login_limiter, "hit", lambda key: keys.append(key) or True)
    code = repo.create_invite_code().code
    client.post("/api/session", json={"code": code}, headers={"CF-Connecting-IP": "4.4.4.4"})
    assert keys == ["4.4.4.4"]


# --- sms provider guard ---

def test_get_sms_misconfiguration_is_503(monkeypatch):
    from fastapi import HTTPException

    def boom():
        raise RuntimeError("SMS_PROVIDER=console is not allowed when APP_ENV=production")

    routes._cached_sms_provider.cache_clear()
    monkeypatch.setattr(routes, "get_sms_provider", boom)
    with pytest.raises(HTTPException) as exc:
        routes.get_sms()
    assert exc.value.status_code == 503 and exc.value.detail == "Sign-in is temporarily unavailable"
    routes._cached_sms_provider.cache_clear()


def test_otp_request_reports_cooldown_as_retry_after(client, sms):
    from newtalk.auth import otp
    r = client.post("/api/auth/otp/request", json={"phone": PHONE})
    assert r.json()["retry_after"] == int(otp.RESEND_COOLDOWN.total_seconds())


# --- trial edge cases ---

def test_expired_user_can_sign_in_and_sees_expired(client, sms, repo):
    uid = _onboard(client, sms)
    past = datetime.datetime.utcnow() - datetime.timedelta(days=1)
    _set_trial(repo, uid, trial_started_at=past - datetime.timedelta(days=5), trial_ends_at=past)
    client.delete("/api/session")
    with repo.session_scope() as s:
        s.execute(text("DELETE FROM otp_challenges"))
    sign_in(client, sms)
    me = client.get("/api/me").json()
    assert me["trial"]["status"] == "expired" and me["entitled"] is False


def test_consent_toggle_does_not_move_trial_end(client, sms, repo):
    uid = _onboard(client, sms)
    before = repo.get_user(uid).trial_ends_at
    assert client.post("/api/me/consent", json={"granted": False}).status_code == 200
    assert client.post("/api/me/consent", json={"granted": True}).status_code == 200
    assert repo.get_user(uid).trial_ends_at == before


def test_consent_for_user_without_phone_starts_no_trial(client, repo):
    code = repo.create_invite_code().code
    uid = client.post("/api/session", json={"code": code}).json()["user_id"]
    client.put("/api/me", json=PROFILE)
    client.post("/api/me/consent", json={"granted": True})
    assert repo.get_user(uid).trial_started_at is None
