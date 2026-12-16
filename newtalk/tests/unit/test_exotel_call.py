import base64
import datetime
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from newtalk.api import security
from newtalk.config import settings
from newtalk.db.repository import NewTalkRepository
from newtalk.tests.unit.phone_harness import ScriptedTTS
from newtalk.voice import exotel_call, session as session_mod
from newtalk.voice.barge_in import BargeInPolicy
from newtalk.voice.clock import RealClock
from newtalk.voice.phone_transport import PhoneTransport
from newtalk.voice.timings import SessionTimings


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "SESSION_SECRET", "s3cret")
    monkeypatch.setattr(settings, "MAX_PHONE_CALLS", 2)


@pytest.fixture
def repo(tmp_path):
    r = NewTalkRepository(f"sqlite:///{tmp_path / 'e.db'}")
    r.create_tables()
    return r


@pytest.fixture
def world(repo, monkeypatch):
    user, _ = repo.get_or_create_phone_user(
        "+919876543210", datetime.datetime(2026, 12, 1)
    )
    repo.upsert_profile(
        user.id, call_name="Asha", interests=["tech"], language="en", call_time="07:30"
    )
    repo.set_consent(user.id, True)
    briefing = repo.create_briefing(
        "Sensex fell today. " * 30, 100, story_count=1, user_id=user.id
    )
    repo.claim_call_slot(user.id, datetime.date(2026, 12, 8), "scheduled", briefing.id)
    token = security.issue_call_token(repo, user.id, briefing.id)

    def fake_build(repo, token_row, profile, briefing, line, rate, on_opt_out, metrics):
        clock = RealClock()
        transport = PhoneTransport(line, clock)
        tts = ScriptedTTS(clock, synth_s=0.0, sec_per_char=0.02, rate=rate)
        session = session_mod.JiyaSession(
            transport,
            repo,
            user_id=token_row.user_id,
            language="en",
            call_name="Asha",
            tts=tts,
            external_stt=True,
            prefetch_window=2,
            min_chunk_chars=150,
            clock=clock,
            timings=SessionTimings(
                call_max_s=30, wrapup_s=25, idle_prompt_s=5, idle_goodbye_s=5
            ),
            barge_policy=BargeInPolicy(),
            on_opt_out=on_opt_out,
            metrics=metrics,
        )
        transport.bind(session)
        return session, transport

    monkeypatch.setattr(exotel_call, "build_session", fake_build)
    monkeypatch.setattr(exotel_call, "emit_metrics", lambda *a, **k: None)
    app = FastAPI()
    app.include_router(exotel_call.router)
    app.dependency_overrides[security.get_repo] = lambda: repo
    monkeypatch.setattr(exotel_call, "get_repo", lambda: repo)
    return {"client": TestClient(app), "token": token, "user": user}


def read_until(ws, kinds, limit=300):
    seen = []
    for _ in range(limit):
        message = json.loads(ws.receive_text())
        seen.append(message)
        if message["event"] in kinds:
            return seen
    raise AssertionError(f"never saw {kinds}")


def start_event(sid="MZ1", call="CA1", rate=16000):
    return json.dumps(
        {
            "event": "start",
            "stream_sid": sid,
            "start": {
                "stream_sid": sid,
                "call_sid": call,
                "media_format": {
                    "encoding": "audio/x-raw",
                    "sample_rate": str(rate),
                    "bit_rate": "16",
                },
            },
        }
    )


def test_bad_token_is_rejected(world):
    with pytest.raises(Exception):
        with world["client"].websocket_connect("/ws/exotel/not.valid") as ws:
            ws.receive_text()


def test_call_streams_media_frames_and_marks_attempt_answered(world, repo):
    with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
        ws.send_text(json.dumps({"event": "connected"}))
        ws.send_text(start_event())
        media = [e for e in read_until(ws, {"media"}) if e["event"] == "media"][0]
        assert media["stream_sid"] == "MZ1"
        assert len(base64.b64decode(media["media"]["payload"])) == 3200
        ws.send_text(
            json.dumps(
                {"event": "stop", "stream_sid": "MZ1", "stop": {"reason": "callended"}}
            )
        )
    attempt = repo.get_call_attempt(
        world["user"].id, datetime.date(2026, 12, 8), "scheduled"
    )
    assert attempt.provider_call_id == "CA1" and attempt.status in (
        "answered",
        "completed",
    )
    assert attempt.answered_at is not None


def test_token_is_single_use(world):
    with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
        ws.send_text(start_event())
        ws.send_text(
            json.dumps(
                {"event": "stop", "stream_sid": "MZ1", "stop": {"reason": "stopped"}}
            )
        )
    with pytest.raises(Exception):
        with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
            ws.receive_text()


def test_dtmf_9_pauses_the_user_and_the_server_hangs_up(world, repo):
    with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
        ws.send_text(start_event())
        read_until(ws, {"media"})
        ws.send_text(
            json.dumps(
                {
                    "event": "dtmf",
                    "stream_sid": "MZ1",
                    "dtmf": {"digit": "9", "duration": "100"},
                }
            )
        )
        read_until(ws, {"clear"})
        with pytest.raises(Exception):  # then the server closes the socket (hang up)
            for _ in range(600):
                ws.receive_text()
    assert repo.get_profile(world["user"].id).paused == 1


def test_unknown_dtmf_digits_are_ignored(world):
    with world["client"].websocket_connect(f"/ws/exotel/{world['token']}") as ws:
        ws.send_text(start_event())
        read_until(ws, {"media"})
        ws.send_text(
            json.dumps(
                {
                    "event": "dtmf",
                    "stream_sid": "MZ1",
                    "dtmf": {"digit": "5", "duration": "100"},
                }
            )
        )
        read_until(ws, {"media"})
        ws.send_text(
            json.dumps(
                {"event": "stop", "stream_sid": "MZ1", "stop": {"reason": "callended"}}
            )
        )
