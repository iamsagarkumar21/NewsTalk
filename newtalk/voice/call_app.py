"""
Jiya local voice server (development): WebSocket client for a local microphone.

Usage:
    python3 -m newtalk.voice.call_app

Endpoints:
    WS   ws://localhost:8001/ws/client     — local mic client

Production phone calls go through Exotel (newtalk/voice/exotel_call.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from dotenv import load_dotenv

for _p in [Path(__file__).resolve().parent.parent / ".env",
           Path(__file__).resolve().parent.parent.parent / ".env"]:
    if _p.exists():
        load_dotenv(dotenv_path=_p, override=False)
        break

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import uvicorn

from newtalk.config.settings import HOST, PORT, DATABASE_URL
from newtalk.db.repository import NewTalkRepository
from newtalk.voice.session import JiyaSession, WebSocketTransport

logger = logging.getLogger(__name__)

VOICE_PORT = PORT + 1
app = FastAPI(title="Jiya Voice Server")


@app.websocket("/ws/client")
async def ws_client_handler(ws: WebSocket):
    await ws.accept()
    repo = NewTalkRepository(DATABASE_URL)
    repo.create_tables()
    transport = WebSocketTransport(ws)
    session = JiyaSession(transport, repo)
    stt_task = asyncio.create_task(session._stt_loop())
    briefing_task = None

    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes"):
                await session.feed_audio(msg["bytes"])
            elif msg.get("text"):
                data = json.loads(msg["text"])
                if data.get("type") == "start_briefing":
                    bid = data.get("briefing_id")
                    if bid:
                        session.briefing = repo.get_briefing(bid)
                    briefing_task = asyncio.create_task(session._run_briefing())
                elif data.get("type") == "stop":
                    await session.stop()
                    break
    except WebSocketDisconnect:
        pass
    finally:
        await session.stop()
        stt_task.cancel()
        if briefing_task:
            briefing_task.cancel()


@app.get("/health")
def health():
    return {"status": "ok", "assistant": "Jiya"}


def main():
    logging.basicConfig(level=logging.INFO)
    logger.info("Jiya voice server on http://%s:%d", HOST, VOICE_PORT)
    logger.info("  WebSocket client: ws://127.0.0.1:%d/ws/client", VOICE_PORT)
    uvicorn.run(app, host=HOST, port=VOICE_PORT)


if __name__ == "__main__":
    main()
