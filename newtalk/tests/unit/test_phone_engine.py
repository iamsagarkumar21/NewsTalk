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


def clears(rig):
    return rig.line.times("clear")


def test_real_words_stop_jiya_within_400ms_of_the_first_word():
    async def scenario():
        rig = build_rig()
        await start(rig)
        await rig.clock.advance(5.0)
        rig.session.on_vad_start()
        await rig.clock.advance(0.25)
        assert not clears(rig)  # no words yet: still holding
        t_word = rig.clock.now()
        rig.session.on_interim("ruko")
        await rig.clock.advance(0.1)
        assert clears(rig) and clears(rig)[0] - t_word <= 0.4
        frames_at_clear = len(rig.line.times("frame"))
        await rig.clock.advance(1.0)
        assert len(rig.line.times("frame")) == frames_at_clear  # silence while the user talks

    asyncio.run(scenario())


def test_fillers_never_interrupt():
    async def scenario():
        rig = build_rig()
        await start(rig)
        await rig.clock.advance(5.0)
        frames = len(rig.line.times("frame"))
        rig.session.on_vad_start()
        rig.session.on_interim("hmm")
        await rig.clock.advance(0.4)
        rig.session.on_final("hmm")
        await rig.clock.advance(1.0)
        assert not clears(rig)
        assert len(rig.line.times("frame")) > frames + 5  # kept talking

    asyncio.run(scenario())


def test_vad_only_cough_cuts_after_hold_then_she_resumes():
    async def scenario():
        rig = build_rig(SessionTimings(vad_hold_s=0.8, barge_resume_s=1.0))
        await start(rig)
        await rig.clock.advance(5.0)
        rig.session.on_vad_start()
        await rig.clock.advance(0.7)
        assert not clears(rig)
        await rig.clock.advance(0.3)
        assert len(clears(rig)) == 1
        frames = len(rig.line.times("frame"))
        await rig.clock.advance(3.0)  # nothing was said: she carries on
        assert len(rig.line.times("frame")) > frames

    asyncio.run(scenario())


def test_pause_command_is_silent_then_resumes_after_the_pause_window():
    async def scenario():
        rig = build_rig(SessionTimings(pause_s=6.0))
        await start(rig)
        await rig.clock.advance(5.0)
        rig.session.on_vad_start()
        rig.session.on_interim("ruko")
        rig.session.on_final("ruko ek minute")
        await rig.clock.advance(3.0)  # the short acknowledgement ("Sure, go ahead...") has finished playing
        assert rig.session.phrases["pause_ack"] in rig.tts.spoken
        quiet_start = len(rig.line.times("frame"))
        await rig.clock.advance(1.5)
        assert len(rig.line.times("frame")) == quiet_start  # paused: nothing sent
        await rig.clock.advance(6.0)
        assert len(rig.line.times("frame")) > quiet_start  # resumed

    asyncio.run(scenario())


def test_echo_of_her_own_voice_does_not_interrupt():
    async def scenario():
        rig = build_rig()
        await start(rig)
        await rig.clock.advance(3.0)
        rig.session.on_vad_start()
        rig.session.on_interim("Sensex fell about two hundred points today as foreign investors")
        await rig.clock.advance(0.3)
        assert not clears(rig)

    asyncio.run(scenario())


def test_gapless_between_chunks_with_slow_tts():
    async def scenario():
        rig = build_rig()
        rig.tts.synth_s = 0.7
        await start(rig)
        await rig.clock.advance(40.0)
        frames = rig.line.times("frame")
        gaps = [b - a for a, b in zip(frames, frames[1:])]
        assert max(gaps) <= 0.35, f"audible gap of {max(gaps):.2f}s between frames"

    asyncio.run(scenario())


def test_barge_in_during_the_first_chunk_does_not_crash():
    async def scenario():
        rig = build_rig()
        await start(rig)
        await rig.clock.advance(0.5)
        rig.session.on_vad_start()
        rig.session.on_interim("stop")
        await rig.clock.advance(5.0)
        assert rig.session.running

    asyncio.run(scenario())
