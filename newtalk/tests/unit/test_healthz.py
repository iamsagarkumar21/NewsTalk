import datetime
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from newtalk.api import routes, security
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.scheduler import daily_job

DAY = datetime.date(2026, 12, 8)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'h.db'}")
    r.create_tables()
    monkeypatch.setattr(security, "_repo", r)
    return r


def test_healthz_ok_when_db_and_scheduler_are_up(repo, monkeypatch):
    monkeypatch.setattr(daily_job, "scheduler", SimpleNamespace(running=True))
    monkeypatch.setattr(daily_job, "_telephony", object())
    monkeypatch.setattr(
        daily_job,
        "_last_pipeline_at",
        datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=30),
    )
    r = TestClient(daily_job.app).get("/healthz")
    body = r.json()
    assert r.status_code == 200 and body["status"] == "ok"
    assert (
        body["db"] is True
        and body["scheduler"] is True
        and body["telephony"] == "exotel"
    )
    assert (
        body["calls_enabled"] is settings.CALLS_ENABLED
        and 29 <= body["last_pipeline_age_min"] <= 31
    )
    assert (
        "Content-Security-Policy" not in r.headers
        or "script-src 'self'" not in r.headers.get("Content-Security-Policy", "")
    )


def test_healthz_degraded_without_scheduler(repo, monkeypatch):
    monkeypatch.setattr(daily_job, "scheduler", SimpleNamespace(running=False))
    monkeypatch.setattr(daily_job, "_telephony", None)
    monkeypatch.setattr(daily_job, "_last_pipeline_at", None)
    r = TestClient(daily_job.app).get("/healthz")
    assert r.status_code == 503 and r.json()["status"] == "degraded"
    assert r.json()["telephony"] == "none" and r.json()["last_pipeline_age_min"] is None


def test_healthz_degraded_when_db_ping_fails(monkeypatch):
    class Broken:
        def session_scope(self):
            raise RuntimeError("db down")

    monkeypatch.setattr(security, "_repo", Broken())
    monkeypatch.setattr(daily_job, "scheduler", SimpleNamespace(running=True))
    r = TestClient(daily_job.app).get("/healthz")
    assert r.status_code == 503 and r.json()["db"] is False


def test_admin_call_summary(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "ADMIN_API_KEY", "adm")
    metrics = tmp_path / "m.jsonl"
    metrics.write_text(
        "\n".join(
            json.dumps({"first_audio_s": 1.5, "barge_in_ms": [320]}) for _ in range(3)
        )
    )
    monkeypatch.setattr(routes, "CALL_METRICS_PATH", metrics)
    user, _ = repo.get_or_create_phone_user(
        "+919876543210", datetime.datetime(2026, 12, 1)
    )
    a = repo.claim_call_slot(user.id, DAY, "scheduled")
    repo.update_call_attempt(a.id, status="completed", duration_s=180)
    b = repo.claim_call_slot(user.id, DAY, "retry")
    repo.update_call_attempt(b.id, status="missed")
    monkeypatch.setattr(routes, "_today_ist", lambda: DAY)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[security.get_repo] = lambda: repo
    client = TestClient(app)
    assert client.get("/api/admin/calls/summary").status_code in (401, 422)
    body = client.get("/api/admin/calls/summary", headers={"X-Admin-Key": "adm"}).json()
    assert (
        body["attempts"] == {"completed": 1, "missed": 1}
        and body["minutes_used"] == 3.0
    )
    assert (
        body["metrics"]["calls"] == 3 and body["metrics"]["first_audio_s"]["p50"] == 1.5
    )
