#!/usr/bin/env python3
"""Exotel media-stream spike (Part 4, Task 0): ONE real call to the owner's own phone.

It starts a tiny server, places an Exotel outbound call to SPIKE_TO and records what Exotel really does, so the
"Verified facts" in the Part 4 plan can be confirmed or corrected before launch.

    # tunnel first (cloudflared tunnel --url http://localhost:8765  or  ngrok http 8765), then:
    python scripts/exotel_spike.py --public https://<tunnel-host> [--close-after 20]

Needs in newtalk/.env: EXOTEL_SID, EXOTEL_API_KEY, EXOTEL_API_TOKEN, EXOTEL_CALLER_ID, and SPIKE_TO (YOUR OWN number,
E.164). It never dials anything else. Phone numbers are masked in all output. The raw findings file
(logs/exotel_spike.jsonl) is gitignored; copy only the answers into docs/superpowers/notes/2026-12-exotel-spike.md.

What it answers, per call: (a) media_format, (b) sample-rate honoured, (c) query/custom params delivered,
(d) frame size and cadence, (e) mark echo and its delay, (f) media still arriving after `clear` was sent,
(g) whether closing the socket from our side ends the call (use --close-after), (h) status-callback payload,
(i) ring/pickup -> `start` delay.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect  # noqa: E402

from newtalk.observability import mask_phones  # noqa: E402

PORT = 8765
OUT = ROOT / "logs" / "exotel_spike.jsonl"
STATE: dict = {"t_dial": None, "findings": {}, "close_after": None}


def mask_all(text: str) -> str:
    """Mask +91 numbers and any other run of 10+ digits (Exotel may echo numbers without +91)."""
    import re

    return re.sub(
        r"\d{10,}",
        lambda m: "•" * (len(m.group()) - 3) + m.group()[-3:],
        mask_phones(text),
    )


def _mask_values(value):
    """Mask phone-like digits in string values only (timestamps and counters stay numeric)."""
    if isinstance(value, str):
        return mask_all(value)
    if isinstance(value, dict):
        return {k: _mask_values(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask_values(v) for v in value]
    return value


def record(kind: str, **data) -> None:
    line = json.dumps({"t": round(time.time(), 3), "kind": kind, **_mask_values(json.loads(json.dumps(data, default=str)))}, ensure_ascii=False)
    print(line)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("a") as handle:
        handle.write(line + "\n")


def build_connect_form(
    to: str, caller_id: str, public: str, close_after: int | None = None
) -> dict:
    """The exact Calls/connect form (same fields as telephony.exotel.ExotelProvider.place_call)."""
    host = urlparse(public).netloc
    return {
        "From": to,
        "CallerId": caller_id,
        "StreamUrl": f"wss://{host}/ws/spike/1?sample-rate=16000&probe=hello",
        "StreamType": "bidirectional",
        "StatusCallback": f"https://{host}/status?k=spike",
        "StatusCallbackEvents[]": "terminal",
        "StatusCallbackContentType": "application/json",
        "TimeLimit": "60",
        "CustomField": "a=spike",
    }


def make_app():
    app = FastAPI()

    @app.post("/status")
    async def status(request: Request):
        raw = (await request.body()).decode("utf-8", "replace")
        record(
            "status_callback",
            content_type=request.headers.get("content-type"),
            body=raw[:2000],
            secs_since_dial=_since_dial(),
        )
        return {"ok": True}

    @app.websocket("/ws/spike/{n}")
    async def ws_spike(ws: WebSocket, n: str):
        await ws.accept()
        t0 = time.time()
        record("ws_open", query=dict(ws.query_params), secs_since_dial=_since_dial())
        stream_sid = ""
        frames: list[float] = []
        sizes: set[int] = set()
        after_clear = 0
        cleared_at: float | None = None
        sent_mark_at: float | None = None
        tasks: list[asyncio.Task] = []

        async def echo(payload: str):
            nonlocal sent_mark_at, cleared_at
            await asyncio.sleep(1.0)
            await ws.send_text(
                json.dumps(
                    {
                        "event": "media",
                        "stream_sid": stream_sid,
                        "media": {"payload": payload},
                    }
                )
            )
            if sent_mark_at is None:
                sent_mark_at = time.time()
                await ws.send_text(
                    json.dumps(
                        {
                            "event": "mark",
                            "stream_sid": stream_sid,
                            "mark": {"name": "spike-1"},
                        }
                    )
                )
                tasks.append(asyncio.create_task(clear_later()))

        async def clear_later():
            nonlocal cleared_at
            await asyncio.sleep(5.0)
            cleared_at = time.time()
            await ws.send_text(json.dumps({"event": "clear", "stream_sid": stream_sid}))
            record("sent_clear")

        async def close_later(seconds: int):
            await asyncio.sleep(seconds)
            record("closing_socket_from_our_side", after_s=seconds)
            await ws.close()

        try:
            while True:
                msg = json.loads(await ws.receive_text())
                event = msg.get("event")
                if event == "start":
                    stream_sid = msg.get("stream_sid") or msg.get("start", {}).get(
                        "stream_sid", ""
                    )
                    record(
                        "start_event",
                        full=msg,
                        secs_since_dial=_since_dial(),
                        secs_since_open=round(time.time() - t0, 2),
                    )
                    if STATE["close_after"]:
                        tasks.append(
                            asyncio.create_task(close_later(STATE["close_after"]))
                        )
                elif event == "media":
                    raw = base64.b64decode(msg["media"]["payload"])
                    now = time.time()
                    frames.append(now)
                    sizes.add(len(raw))
                    if cleared_at and now > cleared_at:
                        after_clear += 1
                    if len(frames) == 1:
                        record(
                            "first_media",
                            bytes=len(raw),
                            secs_since_open=round(now - t0, 2),
                        )
                    if len(frames) <= 3:
                        tasks.append(asyncio.create_task(echo(msg["media"]["payload"])))
                elif event == "mark":
                    record(
                        "mark_echo",
                        name=msg.get("mark", {}).get("name"),
                        secs_after_mark_sent=round(time.time() - sent_mark_at, 2)
                        if sent_mark_at
                        else None,
                    )
                else:
                    record("event", type=event, body=msg)
        except WebSocketDisconnect:
            pass
        finally:
            for task in tasks:
                task.cancel()
            gaps = [round(b - a, 3) for a, b in zip(frames, frames[1:])]
            record(
                "summary",
                media_frames=len(frames),
                frame_sizes=sorted(sizes),
                median_gap_s=sorted(gaps)[len(gaps) // 2] if gaps else None,
                media_after_clear=after_clear,
            )

    return app


def _since_dial() -> float | None:
    return round(time.time() - STATE["t_dial"], 2) if STATE["t_dial"] else None


def load_env() -> None:
    from dotenv import load_dotenv

    for path in (ROOT / "newtalk" / ".env", ROOT / ".env"):
        if path.exists():
            load_dotenv(path, override=False)
            return


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--public",
        required=True,
        help="public https:// URL of the tunnel to localhost:%d" % PORT,
    )
    parser.add_argument(
        "--close-after",
        type=int,
        default=None,
        help="close the socket N s after start (tests hang-up)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the masked request and exit; place no call",
    )
    args = parser.parse_args(argv[1:])

    load_env()
    needed = (
        "EXOTEL_SID",
        "EXOTEL_API_KEY",
        "EXOTEL_API_TOKEN",
        "EXOTEL_CALLER_ID",
        "SPIKE_TO",
    )
    missing = [name for name in needed if not os.getenv(name)]
    if missing:
        print("missing in newtalk/.env: " + ", ".join(missing), file=sys.stderr)
        return 2
    if not args.public.startswith("https://"):
        print("--public must be an https:// URL", file=sys.stderr)
        return 2

    form = build_connect_form(
        os.environ["SPIKE_TO"], os.environ["EXOTEL_CALLER_ID"], args.public
    )
    record("request_form", form=form)
    if args.dry_run:
        return 0

    import httpx
    import uvicorn

    STATE["close_after"] = args.close_after
    threading.Thread(
        target=lambda: uvicorn.run(
            make_app(), host="127.0.0.1", port=PORT, log_level="warning"
        ),
        daemon=True,
    ).start()
    time.sleep(1.5)
    url = f"https://api.in.exotel.com/v1/Accounts/{os.environ['EXOTEL_SID']}/Calls/connect"
    STATE["t_dial"] = time.time()
    response = httpx.post(
        url,
        data=form,
        auth=(os.environ["EXOTEL_API_KEY"], os.environ["EXOTEL_API_TOKEN"]),
        timeout=20,
    )
    record("connect_response", http=response.status_code, body=response.text[:1500])
    if response.status_code >= 400:
        return 1
    print(
        "\nCall placed. Answer, speak ~10 s (you should hear your own voice echoed after 1 s), then hang up."
    )
    print(
        "Run once more with --close-after 20 and DON'T hang up: does the call end by itself? Ctrl-C when done."
    )
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
