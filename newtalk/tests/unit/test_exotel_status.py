import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from newtalk.api import security
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.telephony import status

D = datetime.date(2026, 12, 8)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "EXOTEL_STATUS_SECRET", "k3y")
    repo = NewTalkRepository(f"sqlite:///{tmp_path / 's.db'}")
    repo.create_tables()
    user, _ = repo.get_or_create_phone_user(
        "+919876543210", datetime.datetime(2026, 12, 1)
    )
    attempt = repo.claim_call_slot(user.id, D, "scheduled", None)
    repo.update_call_attempt(attempt.id, status="dialing", provider_call_id="CA9")
    app = FastAPI()
    app.include_router(status.router)
    app.dependency_overrides[security.get_repo] = lambda: repo
    return TestClient(app), repo, user, attempt


def post(client, body, key="k3y"):
    return client.post(f"/telephony/exotel/status?k={key}", json=body)


def test_wrong_key_is_401(setup):
    client, *_ = setup
    assert (
        post(client, {"CallSid": "CA9", "Status": "completed"}, key="nope").status_code
        == 401
    )


@pytest.mark.parametrize(
    "exotel, ours", [("no-answer", "missed"), ("busy", "missed"), ("failed", "failed")]
)
def test_unanswered_outcomes(setup, exotel, ours):
    client, repo, user, attempt = setup
    r = post(client, {"CallSid": "CA9", "Status": exotel, "ConversationDuration": 0})
    assert r.status_code == 200 and r.json()["matched"] is True
    assert repo.get_attempt(attempt.id).status == ours


def test_completed_sets_duration_and_late_events_do_not_downgrade(setup):
    client, repo, user, attempt = setup
    post(client, {"CallSid": "CA9", "Status": "completed", "ConversationDuration": 187})
    post(client, {"CallSid": "CA9", "Status": "no-answer"})
    row = repo.get_attempt(attempt.id)
    assert row.status == "completed" and row.duration_s == 187


def test_completed_with_zero_talk_time_counts_as_missed(setup):
    client, repo, user, attempt = setup
    post(client, {"CallSid": "CA9", "Status": "completed", "ConversationDuration": 0})
    assert repo.get_attempt(attempt.id).status == "missed"


def test_attempt_found_through_custom_field_when_sid_is_unknown(setup):
    client, repo, user, attempt = setup
    post(
        client,
        {
            "CallSid": "CA-other",
            "Status": "no-answer",
            "CustomField": f"a={attempt.id}",
        },
    )
    assert repo.get_attempt(attempt.id).status == "missed"


def test_unknown_call_is_acknowledged(setup):
    client, *_ = setup
    r = post(client, {"CallSid": "CA-unknown", "Status": "completed"})
    assert r.status_code == 200 and r.json()["matched"] is False


def test_form_encoded_body_is_accepted(setup):
    client, repo, user, attempt = setup
    r = client.post(
        "/telephony/exotel/status?k=k3y",
        data={"CallSid": "CA9", "Status": "busy", "ConversationDuration": "0"},
    )
    assert r.status_code == 200 and repo.get_attempt(attempt.id).status == "missed"
