#!/usr/bin/env python3
"""Offline phone-call simulator: runs JiyaSession on a simulated line and prints what happened.

Virtual mode (default) runs on a deterministic clock in milliseconds. `--realtime --real-tts` runs on
the wall clock with real edge-tts audio so the WAV can be listened to (needs internet).

    .venv/bin/python scripts/simulate_call.py --scenario scenarios/barge.json --seconds 45 --wav /tmp/heard.wav
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from newtalk.config.product import CALL_MAX_SECONDS, CALL_WRAPUP_SECONDS, PHONE_SAMPLE_RATE  # noqa: E402
from newtalk.tests.unit.phone_harness import build_rig, start  # noqa: E402
from newtalk.voice.clock import RealClock  # noqa: E402
from newtalk.voice.metrics import CallMetrics  # noqa: E402
from newtalk.voice.timings import SessionTimings  # noqa: E402


async def run(args) -> int:
    steps = sorted(json.loads(Path(args.scenario).read_text()), key=lambda s: s["at"]) if args.scenario else []
    metrics = CallMetrics(user_id=None)
    clock = RealClock() if args.realtime else None
    tts = None
    if args.real_tts:
        from newtalk.voice.tts_providers import tts_for

        tts = tts_for("en", "pcm16", PHONE_SAMPLE_RATE)
    timings = SessionTimings(call_max_s=CALL_MAX_SECONDS, wrapup_s=CALL_WRAPUP_SECONDS)
    rig = build_rig(timings, sentences=args.sentences, clock=clock, tts=tts, metrics=metrics)
    origin = rig.clock.now()
    metrics.started_at = origin
    await start(rig)

    async def wait_until(t: float) -> None:
        delta = origin + t - rig.clock.now()
        if delta <= 0:
            return
        if args.realtime:
            await asyncio.sleep(delta)
        else:
            await rig.clock.advance(delta)

    session = rig.session
    for step in steps:
        if step["at"] > args.seconds:
            break
        await wait_until(step["at"])
        kind = step["do"]
        if kind == "vad":
            session.on_vad_start()
        elif kind == "interim":
            session.on_interim(step["text"])
        elif kind == "final":
            session.on_final(step["text"])
        elif kind == "dtmf":
            asyncio.create_task(session.on_dtmf(step["digit"]))
        else:
            raise SystemExit(f"unknown scenario step: {kind}")
    await wait_until(args.seconds)

    print("t(s)    event")
    last_frame = None
    for t, kind, payload in rig.line.events:
        if kind == "frame":
            last_frame = t - rig.line.origin
            continue
        if last_frame is not None:
            print(f"{last_frame:7.2f} frames ... (last frame)")
            last_frame = None
        print(f"{t - rig.line.origin:7.2f} {kind} {payload if payload is not None else ''}".rstrip())
    print("\nspoken chunks:", len(rig.tts.spoken) if hasattr(rig.tts, "spoken") else "n/a")
    print("metrics:", json.dumps(metrics.to_dict(args.seconds)))
    if args.wav:
        rig.line.to_wav(args.wav)
        print("wrote", args.wav)
    session.running = False
    await session.stop()
    for task in (rig.stt, rig.briefing_task, rig.limits, rig.idle):
        task.cancel()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", help="JSON list of {at, do, text|digit} steps")
    ap.add_argument("--seconds", type=float, default=45.0)
    ap.add_argument("--sentences", type=int, default=30)
    ap.add_argument("--wav", help="write what the caller would hear")
    ap.add_argument("--realtime", action="store_true", help="wall clock instead of the virtual clock")
    ap.add_argument("--real-tts", action="store_true", help="edge-tts PCM instead of silent scripted TTS")
    args = ap.parse_args()
    if args.real_tts and not args.realtime:
        ap.error("--real-tts needs --realtime (real synthesis takes real time)")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
