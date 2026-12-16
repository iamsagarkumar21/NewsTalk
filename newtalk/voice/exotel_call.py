from __future__ import annotations

import asyncio
import base64
import datetime
import json
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from newtalk.api.security import get_repo, redeem_call_token
from newtalk.config import settings
from newtalk.config.product import (
    CALL_MAX_SECONDS,
    CALL_WRAPUP_SECONDS,
    PHONE_SAMPLE_RATE,
)
from newtalk.voice.barge_in import BargeInPolicy
from newtalk.voice.clock import RealClock
from newtalk.voice.metrics import CallMetrics, emit_metrics
from newtalk.voice.phone_transport import PhoneTransport
from newtalk.voice.session import JiyaSession
from newtalk.voice.timings import SessionTimings
from newtalk.voice.tts_providers import tts_for

logger = logging.getLogger(__name__)
router = APIRouter()
_live = 0


class ExotelLine:
    """PhoneLine over an Exotel bidirectional media stream."""

    def __init__(self, ws: WebSocket, stream_sid: str, sample_rate: int):
        self.ws, self.stream_sid, self.sample_rate = ws, stream_sid, sample_rate

    async def send_frame(self, pcm: bytes) -> None:
        payload = base64.b64encode(pcm).decode("ascii")
        await self.ws.send_text(
            json.dumps(
                {
                    "event": "media",
                    "stream_sid": self.stream_sid,
                    "media": {"payload": payload},
                }
            )
        )

    async def send_mark(self, name: str) -> None:
        await self.ws.send_text(
            json.dumps(
                {"event": "mark", "stream_sid": self.stream_sid, "mark": {"name": name}}
            )
        )

    async def send_clear(self) -> None:
        await self.ws.send_text(
            json.dumps({"event": "clear", "stream_sid": self.stream_sid})
        )

    async def hangup(self) -> None:
        try:
            await self.ws.close()
        except RuntimeError:
            pass


def build_session(repo, token_row, profile, briefing, line, rate, on_opt_out, metrics):
    clock = RealClock()
    transport = PhoneTransport(line, clock)
    session = JiyaSession(
        transport,
        repo,
        user_id=token_row.user_id,
        language=profile.language,
        call_name=profile.call_name,
        tts=tts_for(profile.language, "pcm16", rate),
        external_stt=False,
        stt_sample_rate=rate,
        prefetch_window=2,
        min_chunk_chars=150,
        clock=clock,
        timings=SessionTimings(
            call_max_s=CALL_MAX_SECONDS, wrapup_s=CALL_WRAPUP_SECONDS
        ),
        barge_policy=BargeInPolicy(),
        on_opt_out=on_opt_out,
        metrics=metrics,
    )
    transport.bind(session)
    return session, transport


def _naive_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


@router.websocket("/ws/exotel/{token}")
async def ws_exotel(ws: WebSocket, token: str):
    global _live
    await ws.accept()
    repo = get_repo()
    token_row = redeem_call_token(repo, token)
    if token_row is None:
        await ws.close(code=4401)
        return
    profile = repo.get_profile(token_row.user_id)
    briefing = (
        repo.get_briefing(token_row.briefing_id) if token_row.briefing_id else None
    )
    if profile is None or briefing is None or briefing.user_id != token_row.user_id:
        if token_row.briefing_id:
            repo.update_attempts_for_briefing(
                token_row.user_id,
                token_row.briefing_id,
                status="failed",
                detail="no briefing",
            )
        await ws.close(code=4404)
        return

    session = None
    transport = None
    tasks: list[asyncio.Task] = []
    started = time.time()
    counted = False

    async def on_opt_out():
        repo.set_paused(token_row.user_id, True)

    try:
        while True:
            data = json.loads(await ws.receive_text())
            event = data.get("event")
            if event == "start" and session is None:
                info = data.get("start", {})
                rate = int(
                    info.get("media_format", {}).get("sample_rate") or PHONE_SAMPLE_RATE
                )
                repo.update_attempts_for_briefing(
                    token_row.user_id,
                    briefing.id,
                    status="answered",
                    answered_at=_naive_utc(),
                    provider_call_id=info.get("call_sid"),
                )
                if _live >= settings.MAX_PHONE_CALLS:
                    repo.update_attempts_for_briefing(
                        token_row.user_id,
                        briefing.id,
                        status="failed",
                        detail="capacity",
                    )
                    break
                _live += 1
                counted = True
                line = ExotelLine(
                    ws, data.get("stream_sid") or info.get("stream_sid", ""), rate
                )
                metrics = CallMetrics(token_row.user_id)
                session, transport = build_session(
                    repo, token_row, profile, briefing, line, rate, on_opt_out, metrics
                )
                session.briefing = briefing
                tasks = [
                    asyncio.create_task(session._stt_loop()),
                    asyncio.create_task(session._run_briefing()),
                    asyncio.create_task(session._call_limit_watch()),
                    asyncio.create_task(session._idle_watch()),
                ]
                session._briefing_task = tasks[1]
            elif event == "media" and session is not None:
                await session.feed_audio(base64.b64decode(data["media"]["payload"]))
            elif event == "mark" and transport is not None:
                transport.on_mark(data.get("mark", {}).get("name", ""))
            elif event == "dtmf" and session is not None:
                await session.on_dtmf(str(data.get("dtmf", {}).get("digit", "")))
            elif event == "stop":
                break
            if session is not None and not session.running:
                break
    except (WebSocketDisconnect, RuntimeError):
        pass  # caller hung up, or we closed the socket ourselves (hang-up / hard cap)
    except Exception:
        logger.exception("Exotel call crashed (user=%s)", token_row.user_id)
    finally:
        if counted:
            _live -= 1
        duration = int(time.time() - started)
        if session is not None:
            await session.stop()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            finished = session.qa_mode or not session.running
            repo.update_attempts_for_briefing(
                token_row.user_id,
                briefing.id,
                status="completed" if finished else "answered",
                ended_at=_naive_utc(),
                duration_s=duration,
            )
            if session.metrics:
                emit_metrics(session.metrics, duration)
        try:
            await ws.close()
        except RuntimeError:
            pass
