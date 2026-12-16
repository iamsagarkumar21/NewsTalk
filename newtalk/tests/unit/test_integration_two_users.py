"""End-to-end (minus network): two users, different interests/languages/timezones, one pipeline."""

import datetime
from zoneinfo import ZoneInfo

import pytest

from newtalk.api.security import redeem_call_token
from newtalk.composer.user_briefing import assemble_user_briefing, prewarm_segments
from newtalk.config import settings
from newtalk.db.models import User
from newtalk.db.repository import NewTalkRepository
from newtalk.scheduler.ring import tick
from newtalk.telephony.provider import FakeTelephony
from newtalk.tests.unit.helpers import FakeLLM, seed_cluster


def _make_owner(repo, user_id):
    """Invite redemption creates plan="owner"; mirror that for directly-created users."""
    with repo.session_scope() as session:
        session.get(User, user_id).plan = "owner"


def _phone_user(repo, phone):
    user, _ = repo.get_or_create_phone_user(phone, datetime.datetime(2026, 10, 1))
    _make_owner(repo, user.id)
    return user


@pytest.fixture
def repo():
    r = NewTalkRepository("sqlite:///:memory:")
    r.create_tables()
    return r


def test_two_users_get_personalised_localised_calls_at_their_times(repo, monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://jiya.example")

    seed_cluster(repo, "OpenAI-style startup unveils new AI chip for data centres", source="TechCrunch", score=7.0)
    seed_cluster(repo, "Sensex slips 400 points as FIIs sell banking shares", source="Mint Markets", score=7.2)
    seed_cluster(repo, "SEBI proposes tighter rules for SME IPO listings", source="ET Markets", score=6.4)
    seed_cluster(repo, "IPL: Mumbai beat Chennai in last-ball thriller", source="ESPNcricinfo", score=5.5)

    asha = _phone_user(repo, "+919876500001")  # English, Delhi evening, tech only
    repo.upsert_profile(asha.id, call_name="Asha", interests=["tech"], language="en",
                        call_time="20:00", timezone="Asia/Kolkata")
    repo.set_consent(asha.id, True)

    ravi = _phone_user(repo, "+919876500002")  # Hinglish, tech + stocks
    repo.upsert_profile(ravi.id, call_name="Ravi", interests=["tech", "markets"],
                        free_text="SEBI and IPOs", language="hinglish",
                        call_time="20:30", timezone="Asia/Kolkata")
    repo.set_consent(ravi.id, True)

    # the shared pipeline pre-generates segments once for everyone's languages
    llm = FakeLLM()
    prewarm_segments(repo, {"tech", "markets"}, {"en", "hinglish"}, llm=llm)
    warm_calls = llm.calls

    tel = FakeTelephony()
    ist = ZoneInfo("Asia/Kolkata")
    day = lambda h, m: datetime.datetime(2026, 10, 15, h, m, tzinfo=ist)

    def assemble(uid, repo_):
        return assemble_user_briefing(uid, repo_, llm=llm)

    tick(repo, now=day(19, 52), telephony=tel, assemble=assemble)
    tick(repo, now=day(20, 0), telephony=tel, assemble=assemble)
    assert [c["to"] for c in tel.calls] == ["+919876500001"], "Ravi is not due until 20:30"
    asha_attempt = repo.get_call_attempt(asha.id, datetime.date(2026, 10, 15), "scheduled")
    repo.update_attempts_for_briefing(asha.id, asha_attempt.briefing_id, status="answered")

    tick(repo, now=day(20, 20), telephony=tel, assemble=assemble)
    tick(repo, now=day(20, 30), telephony=tel, assemble=assemble)
    assert [c["to"] for c in tel.calls] == ["+919876500001", "+919876500002"]
    assert llm.calls == warm_calls, "assembling for two users made no extra LLM calls"

    briefings = {}
    for placed in tel.calls:
        row = redeem_call_token(repo, placed["token"])
        briefings[placed["to"]] = (row.user_id, repo.get_briefing(row.briefing_id))

    asha_user, asha_b = briefings["+919876500001"]
    ravi_user, ravi_b = briefings["+919876500002"]
    assert asha_user == asha.id and ravi_user == ravi.id

    asha_titles = [s.cluster.representative_title for s in asha_b.stories]
    ravi_titles = [s.cluster.representative_title for s in ravi_b.stories]
    assert any("AI chip" in t for t in asha_titles)
    assert not any("IPL" in t or "SEBI" in t for t in asha_titles)
    assert any("SEBI" in t for t in ravi_titles) and any("Sensex" in t for t in ravi_titles)
    assert not any("IPL" in t for t in ravi_titles)

    assert asha_b.script_text.startswith("Hey Asha!")
    assert "Ravi" in ravi_b.script_text
    assert any("ऀ" <= ch <= "ॿ" for ch in ravi_b.script_text)
    assert not any("ऀ" <= ch <= "ॿ" for ch in asha_b.script_text)
