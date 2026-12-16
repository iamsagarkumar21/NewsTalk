import asyncio
from types import SimpleNamespace

import pytest

from newtalk.tests.unit.phone_harness import build_rig, start
from newtalk.voice import session as session_mod
from newtalk.voice.timings import SessionTimings


@pytest.fixture(autouse=True)
def _llm(monkeypatch):
    def fake(role, messages, **kw):
        msg = SimpleNamespace(content="Short direct answer.")
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(session_mod, "call_llm", fake)


def test_wrapup_then_hard_cap():
    async def scenario():
        rig = build_rig(SessionTimings(call_max_s=90.0, wrapup_s=45.0), sentences=30)
        await start(rig)
        await rig.clock.advance(46.0)
        assert rig.session._wrapup  # flag raised; the closing line plays after the current chunk
        await rig.clock.advance(45.0)
        assert not rig.session.running
        assert rig.line.times("hangup"), "line must be hung up by the hard cap"
        assert rig.line.times("hangup")[0] <= 91.0  # cap (90 s) + the <=0.25 s playout lead
        assert any("five minutes" in s for s in rig.tts.spoken), rig.tts.spoken[-3:]

    asyncio.run(scenario())


def test_idle_in_qa_mode_prompts_once_then_says_goodbye():
    async def scenario():
        rig = build_rig(SessionTimings(idle_prompt_s=2.0, idle_goodbye_s=2.0), sentences=1)
        await start(rig)
        while not rig.session.qa_mode:  # let the short briefing finish
            await rig.clock.advance(0.5)
        spoken_before = len(rig.tts.spoken)
        await rig.clock.advance(2.6)
        assert rig.tts.spoken[spoken_before:] == [rig.session.phrases["idle_prompt"]]
        await rig.clock.advance(15.0)
        assert rig.session.phrases["idle_goodbye"].format(name="Asha") in rig.tts.spoken
        assert not rig.session.running and rig.line.times("hangup")

    asyncio.run(scenario())


def test_user_activity_resets_idle_prompt():
    async def scenario():
        rig = build_rig(SessionTimings(idle_prompt_s=2.0, idle_goodbye_s=2.0), sentences=1)
        await start(rig)
        while not rig.session.qa_mode:
            await rig.clock.advance(0.5)
        await rig.clock.advance(1.5)
        rig.session.on_vad_start()
        rig.session.on_final("hmm")  # backchannel: dismissed, but it is still a sign of life
        await rig.clock.advance(1.5)
        assert rig.session.phrases["idle_prompt"] not in rig.tts.spoken

    asyncio.run(scenario())


def test_dtmf_9_opts_out_and_ends_the_call():
    async def scenario():
        rig = build_rig(sentences=6)
        await start(rig)
        await rig.clock.advance(3.0)
        dtmf = asyncio.create_task(rig.session.on_dtmf("9"))  # speaking the ack needs virtual time
        await rig.clock.advance(15.0)
        await dtmf
        assert rig.opted_out == [True]
        assert rig.session.phrases["stop_ack"] in rig.tts.spoken
        assert not rig.session.running and rig.line.times("hangup")

    asyncio.run(scenario())


def test_user_goodbye_closes_politely():
    async def scenario():
        rig = build_rig(sentences=6)
        await start(rig)
        await rig.clock.advance(3.0)
        rig.session.on_vad_start()
        rig.session.on_final("ok bye")
        await rig.clock.advance(15.0)
        assert rig.session.phrases["goodbye"].format(name="Asha") in rig.tts.spoken
        assert not rig.session.running and rig.line.times("hangup")

    asyncio.run(scenario())
