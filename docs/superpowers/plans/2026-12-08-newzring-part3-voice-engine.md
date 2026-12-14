# NewzRing Part 3 — Telephony Voice Engine (Barge-in, Fillers, Silence, 5-Minute Cap) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

## Session kickoff prompt (paste this into a fresh session)

> Read `docs/superpowers/specs/2026-12-08-newzring-production-design.md` and then
> `docs/superpowers/plans/2026-12-08-newzring-part3-voice-engine.md`. Execute the plan task by task with TDD
> (superpowers:test-driven-development), commit after each task, and stop at "Definition of done". This part needs **no Exotel
> account**: everything is built and tested against a simulated phone line and a deterministic virtual clock. Never touch the real
> `newtalk.db`; never print API keys.

**Goal:** Make `JiyaSession` behave correctly on a *telephone line*, entirely from the backend: real-time paced playout, backchannel-aware
barge-in ("hmm" never cuts her off, real words do within ~400 ms), silence handling, a hard 5-minute cap with a graceful wrap-up,
DTMF opt-out hook, gapless sentence-to-sentence playback, and latency metrics — all provable offline.

**Architecture:** A carrier-agnostic `PhoneLine` interface (outbound frames/marks/clear/hangup) is adapted to the existing
`VoiceTransport` by `PhoneTransport` + `PacedSender` (real-time pacing with a small lead so the server always knows what the caller has
heard). A pure `BargeInPolicy` state machine decides *interrupt vs. ignore* from VAD/interim/final events. `JiyaSession` gets an injectable
`Clock`, `SessionTimings`, optional policy and metrics, so tests run on a `VirtualClock` in milliseconds. Part 4 plugs Exotel into `PhoneLine`.

**Tech Stack:** Python 3.12 asyncio, `miniaudio` (MP3→PCM, new dependency), existing Deepgram STT client, edge-tts, pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-newzring-production-design.md` (sections 1 and 4 — telephony facts).

## Global Constraints
- Phone audio is **raw PCM s16le mono** (not μ-law). Default line rate `PHONE_SAMPLE_RATE = 16000`; frames are **3 200 bytes** (100 ms at 16 kHz, 200 ms at 8 kHz) — Exotel requires 3 200–100 000 bytes and a multiple of 320.
- Playout lead ≤ `PHONE_LEAD_SECONDS = 0.25` s; barge-in must drop unplayed audio via `clear`.
- Existing browser call (`browser_call.py`) and the legacy WebSocket/Twilio paths must keep working unchanged: all new `JiyaSession` parameters are optional with today's defaults, and the existing unit tests stay green after every task.
- All timing inside `JiyaSession`, `PacedSender` and the policy goes through the injected `Clock` — no `loop.time()` / bare `asyncio.sleep()` left in `session.py` except the explicit `asyncio.sleep(0)`-free paths listed in Task 1.
- Fixed phrases exist in all four phrase sets (`en`, `hinglish`, `hinglish_roman`, `hi`); the existing "every phrase exists for all languages" test must pass.
- No new third-party service; no network in unit tests; never the real DB.

## Review Focus
- User says "hmm / haan / ok / uh-huh" (alone, or while Jiya speaks) → she keeps talking, no `clear`, no Q&A call. "ok go on" / "aage bolo" → handled as commands with no LLM call.
- Noise burst or cough: VAD fires but no words → she is cut only if speech-like activity lasts ≥ `vad_hold_s`, and resumes after `barge_resume_s` if nothing follows.
- Jiya's own voice leaking into the mic (echo): interim text that matches her current script must **not** interrupt her.
- Barge-in during the very first chunk, during a Q&A answer, during the wrap-up line, and exactly at the instant a chunk finishes (race) → no crash, no double-speak, no lost `clear`.
- Slow TTS (0.7 s synth per chunk): next chunk is prefetched so the gap between chunks stays ≤ 100 ms.
- Event-loop hiccup > `lead` (audio underrun): pacer re-bases its timeline instead of drifting; no negative sleeps.
- Hard cap: the wrap-up flag is raised at 270 s, the closing line plays right after the current chunk (worst case ≈ 20 s later plus ≈ 5 s of speech, so it still fits), and the line is hung up at 300 s regardless — even if the user is mid-question or the briefing is mid-sentence.
- Silence in Q&A mode: one gentle prompt, then a polite goodbye; silence *during* the briefing is normal and never triggers a prompt.

## File Structure
| File | Responsibility |
|---|---|
| `newtalk/voice/clock.py` (new) | `Clock` protocol, `RealClock`, deterministic `VirtualClock` |
| `newtalk/voice/timings.py` (new) | `SessionTimings` dataclass (all session durations) |
| `newtalk/voice/pcm.py` (new) | `mp3_to_pcm16`, `PcmTTS` (decode + prefetch + 100 ms frames) |
| `newtalk/voice/phone_transport.py` (new) | `PhoneLine` protocol, `PacedSender`, `PhoneTransport` |
| `newtalk/voice/barge_in.py` (new) | `Decision`, `BargeInPolicy`, `is_backchannel` |
| `newtalk/voice/metrics.py` (new) | `CallMetrics`, `emit_metrics` (JSONL) |
| `newtalk/voice/session.py` | Clock injection, policy wiring, call limits, idle watch, DTMF, closing |
| `newtalk/voice/stt_client.py` | `sample_rate` parameter |
| `newtalk/voice/tts_providers.py` | `tts_for(..., "pcm16", sample_rate)` |
| `newtalk/config/product.py`, `jiya_i18n.py` | New constants and phrases |
| `newtalk/composer/user_briefing.py` | Fit the briefing to the 5-minute budget |
| `newtalk/tests/unit/phone_harness.py` (new) | `SimLine`, `ScriptedTTS`, rig builder used by E2E tests |
| `scripts/simulate_call.py` (new) | Offline scenario runner (+ WAV of what the caller hears) |

---

### Task 1: Inject a Clock into `JiyaSession` (pure refactor)

**Files:**
- Create: `newtalk/voice/clock.py`, `newtalk/voice/timings.py`
- Modify: `newtalk/voice/session.py`
- Test: `newtalk/tests/unit/test_voice_clock.py`

**Interfaces:**
- Produces: `Clock` (`now() -> float`, `async sleep(seconds)`), `RealClock` (`time.monotonic`, `asyncio.sleep`), `VirtualClock` (`t`, `now()`, `sleep()`, `async advance(seconds)` — resolves due sleepers in time order, letting woken tasks run between steps);
  `SessionTimings(barge_resume_s=2.0, pause_s=25.0, vad_hold_s=0.8, idle_prompt_s=8.0, idle_goodbye_s=8.0, call_max_s=0.0, wrapup_s=0.0)` (frozen dataclass; `0.0` limits mean "unlimited");
  `JiyaSession(..., clock: Clock | None = None, timings: SessionTimings | None = None)` with attributes `self._clock`, `self.timings`.

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_voice_clock.py
import asyncio

from newtalk.voice.clock import RealClock, VirtualClock


def test_virtual_clock_wakes_sleepers_in_time_order():
    async def scenario():
        clock = VirtualClock()
        order = []

        async def sleeper(name, secs):
            await clock.sleep(secs)
            order.append((name, round(clock.now(), 3)))

        tasks = [asyncio.create_task(sleeper("b", 2.0)), asyncio.create_task(sleeper("a", 0.5))]
        await clock.advance(1.0)
        assert order == [("a", 0.5)]
        await clock.advance(1.5)
        assert order == [("a", 0.5), ("b", 2.0)]
        await asyncio.gather(*tasks)

    asyncio.run(scenario())


def test_virtual_clock_survives_cancelled_sleepers():
    async def scenario():
        clock = VirtualClock()
        task = asyncio.create_task(clock.sleep(5))
        await clock.advance(1)
        task.cancel()
        await clock.advance(10)  # must not raise on the cancelled future
        assert clock.now() == 11

    asyncio.run(scenario())


def test_real_clock_is_monotonic():
    clock = RealClock()
    a = clock.now()
    asyncio.run(clock.sleep(0.01))
    assert clock.now() > a
```

- [ ] **Step 2: Run to verify it fails** — `.venv/bin/python -m pytest newtalk/tests/unit/test_voice_clock.py -q` → FAIL (module missing).

- [ ] **Step 3: Implement**

```python
# newtalk/voice/clock.py
from __future__ import annotations

import asyncio
import heapq
import itertools
import time
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float: ...
    async def sleep(self, seconds: float) -> None: ...


class RealClock:
    def now(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class VirtualClock:
    """Deterministic discrete-event clock for tests and the offline simulator."""

    def __init__(self) -> None:
        self.t = 0.0
        self._waiters: list[tuple[float, int, asyncio.Future]] = []
        self._seq = itertools.count()

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        future = asyncio.get_running_loop().create_future()
        heapq.heappush(self._waiters, (self.t + max(0.0, seconds), next(self._seq), future))
        await future

    @staticmethod
    async def _settle(rounds: int = 30) -> None:
        for _ in range(rounds):
            await asyncio.sleep(0)

    async def advance(self, seconds: float) -> None:
        end = self.t + seconds
        while True:
            await self._settle()
            if self._waiters and self._waiters[0][0] <= end:
                wake, _, future = heapq.heappop(self._waiters)
                self.t = max(self.t, wake)
                if not future.done():
                    future.set_result(None)
            else:
                break
        self.t = end
        await self._settle()
```

```python
# newtalk/voice/timings.py
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SessionTimings:
    barge_resume_s: float = 2.0   # resume after an interruption that produced no words
    pause_s: float = 25.0         # how long "ruko" keeps Jiya quiet
    vad_hold_s: float = 0.8       # speech-like activity without words this long still interrupts
    idle_prompt_s: float = 8.0    # Q&A silence before the gentle prompt
    idle_goodbye_s: float = 8.0   # further silence before a polite goodbye
    call_max_s: float = 0.0       # hard cap; 0 = unlimited (browser/legacy)
    wrapup_s: float = 0.0         # start closing line here; 0 = never
```

- [ ] **Step 4: Run → PASS** — `.venv/bin/python -m pytest newtalk/tests/unit/test_voice_clock.py -q`.

- [ ] **Step 5: Refactor `session.py` (no behaviour change)**
  1. Imports: `from newtalk.voice.clock import Clock, RealClock` and `from newtalk.voice.timings import SessionTimings`. Keep the module constants `BARGE_RESUME_SECONDS`/`PAUSE_SECONDS` (other code/tests import them) but build defaults from them: `SessionTimings(barge_resume_s=BARGE_RESUME_SECONDS, pause_s=PAUSE_SECONDS)` when `timings is None`.
  2. Constructor gains `clock: Clock | None = None, timings: SessionTimings | None = None`; set `self._clock = clock or RealClock()`, `self.timings = timings or SessionTimings(barge_resume_s=BARGE_RESUME_SECONDS, pause_s=PAUSE_SECONDS)`.
  3. Replace **every** `asyncio.get_running_loop().time()` / `loop.time()` in `JiyaSession` with `self._clock.now()` and every `await asyncio.sleep(x)` with `await self._clock.sleep(x)` (sites: `speech_started`, `ack_started`, `_handle_command` pause/skip/repeat, `_run_briefing` waits, `_stt_loop`). Use `self.timings.barge_resume_s` and `self.timings.pause_s` instead of the module constants. Delete locals (`loop = ...`) that become unused; keep `loop` where `call_soon_threadsafe` / `create_task` still need it.
  4. Make the transcript consumer event-driven so it needs no timeout poll: in `__init__` type `self.transcript_queue: asyncio.Queue[str | None]`; in `_transcript_consumer` replace the `wait_for(..., timeout=0.2)` body with `text = await self.transcript_queue.get(); if text is None: break`; in `stop()` add `await self.transcript_queue.put(None)`.
- [ ] **Step 6: Run the whole unit suite** — `.venv/bin/python -m pytest newtalk/tests/unit -q` → same pass count as before this task.
- [ ] **Step 7: Commit** — `git add newtalk/voice/clock.py newtalk/voice/timings.py newtalk/voice/session.py newtalk/tests/unit/test_voice_clock.py && git commit -m "refactor(voice): inject clock and timings into JiyaSession"`

---

### Task 2: Product constants, new phrases, and the 5-minute briefing budget

**Files:**
- Modify: `newtalk/config/product.py`, `newtalk/config/jiya_i18n.py`, `newtalk/composer/user_briefing.py`
- Test: `newtalk/tests/unit/test_call_budget.py`

**Interfaces:**
- Consumes: `estimate_duration_sec(text) -> int` (words ÷ 140 wpm), `assemble_user_briefing(user_id, repo, llm, max_stories)`.
- Produces: `product.PHONE_SAMPLE_RATE = 16000`, `PHONE_LEAD_SECONDS = 0.25`, `CALL_TARGET_SECONDS = 255` (narration budget inside the 300 s cap); `assemble_user_briefing(..., target_seconds: int | None = None)` (default `CALL_TARGET_SECONDS`) which drops the **least important trailing stories** until the estimated duration fits, always keeping at least one; phrase keys `wrapup`, `idle_prompt`, `idle_goodbye`, `stop_ack` in all four phrase sets.

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_call_budget.py
from newtalk.composer.user_briefing import assemble_user_briefing
from newtalk.config.jiya_i18n import PHRASES
from newtalk.db.repository import NewTalkRepository
from newtalk.tests.unit.helpers import FakeLLM, seed_cluster


def make(repo, n):
    for i in range(n):
        seed_cluster(repo, f"Tech story number {i} about chips", source="TechCrunch", score=8.0 - i * 0.2)
    user = repo.create_user(auth_provider="invite")
    repo.upsert_profile(user.id, call_name="Asha", interests=["tech"], language="en", call_time="07:30")
    return user


def test_briefing_is_trimmed_to_the_time_budget():
    repo = NewTalkRepository("sqlite:///:memory:")
    repo.create_tables()
    user = make(repo, 6)
    full = assemble_user_briefing(user.id, repo, llm=FakeLLM(), max_stories=6, target_seconds=10_000)
    tight = assemble_user_briefing(user.id, repo, llm=FakeLLM(), max_stories=6, target_seconds=90)
    assert full["story_count"] > tight["story_count"] >= 1
    assert repo.get_briefing(tight["briefing_id"]).duration_estimate_sec <= 90


def test_at_least_one_story_survives_an_impossible_budget():
    repo = NewTalkRepository("sqlite:///:memory:")
    repo.create_tables()
    user = make(repo, 3)
    out = assemble_user_briefing(user.id, repo, llm=FakeLLM(), max_stories=3, target_seconds=1)
    assert out["story_count"] == 1


def test_new_phrases_exist_for_every_language():
    for lang, phrases in PHRASES.items():
        for key in ("wrapup", "idle_prompt", "idle_goodbye", "stop_ack"):
            assert phrases[key].strip(), (lang, key)
        assert "{name}" in phrases["wrapup"] and "{name}" in phrases["idle_goodbye"]
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement**
  - Append to `product.py`: `PHONE_SAMPLE_RATE = 16000`, `PHONE_LEAD_SECONDS = 0.25`, `CALL_TARGET_SECONDS = 255`.
  - Add the four keys to each of the four dicts in `PHRASES` (`en`, `hinglish`, `hinglish_roman`, `hi`) with exactly:
    - **en** — `wrapup`: "That's our five minutes. I'll catch you tomorrow, {name}. Take care!"; `idle_prompt`: "Anything else you'd like to ask? Otherwise I'll let you go."; `idle_goodbye`: "Alright, I'll let you go. Same time tomorrow, {name}. Take care!"; `stop_ack`: "Okay, I've paused your daily calls. You can switch them back on in the app anytime. Bye!"
    - **hinglish** (mixed script) — `wrapup`: "आज के हमारे पाँच minute पूरे हुए। कल फिर मिलते हैं, {name}। Take care!"; `idle_prompt`: "कुछ और पूछना है? नहीं तो मैं आपको जाने देती हूँ।"; `idle_goodbye`: "ठीक है, मैं आपको जाने देती हूँ। कल same time पर, {name}। Take care!"; `stop_ack`: "ठीक है, मैंने आपके daily calls रोक दिए हैं। जब चाहें app में दोबारा चालू कर सकते हैं। Bye!"
    - **hinglish_roman** — `wrapup`: "Aaj ke hamare paanch minute poore hue. Kal phir milte hain, {name}. Take care!"; `idle_prompt`: "Kuch aur poochna hai? Nahi toh main aapko jaane deti hoon."; `idle_goodbye`: "Theek hai, main aapko jaane deti hoon. Kal same time par, {name}. Take care!"; `stop_ack`: "Theek hai, maine aapke daily calls rok diye hain. Jab chahein app mein dobara chalu kar sakte hain. Bye!"
    - **hi** — `wrapup`: "आज के हमारे पाँच मिनट पूरे हुए। कल फिर मिलेंगे, {name}। ध्यान रखिए!"; `idle_prompt`: "क्या कुछ और पूछना है? नहीं तो मैं आपको जाने देती हूँ।"; `idle_goodbye`: "ठीक है, मैं आपको जाने देती हूँ। कल इसी समय मिलेंगे, {name}। ध्यान रखिए!"; `stop_ack`: "ठीक है, मैंने आपके रोज़ के कॉल रोक दिए हैं। जब चाहें ऐप में दोबारा चालू कर सकते हैं। नमस्ते!"
  - In `assemble_user_briefing`: add the `target_seconds: int | None = None` parameter (`target_seconds = target_seconds or CALL_TARGET_SECONDS`). Replace the block from `body = "\n\n".join(parts)` to the creation of `full_text` with a helper that is re-evaluated while trimming:

```python
    def render(n: int) -> tuple[str, str]:
        body = "\n\n".join(parts[:n])
        minutes = max(1, round(estimate_duration_sec(body) / 60))
        opening = phrases["opening"].format(
            name=name,
            count=n,
            stories=phrases["story_one"] if n == 1 else phrases["story_many"],
            minutes=minutes,
            minute_word=phrases["minute_one"] if minutes == 1 else phrases["minute_many"],
        )
        return body, f"{opening}\n\n{body}\n\n{phrases['closing']}"

    keep = len(parts)
    while keep > 1 and estimate_duration_sec(render(keep)[1]) > target_seconds:
        keep -= 1
    used = used[:keep]
    body, full_text = render(keep)
```
    (`parts` and `used` are built in the same loop already, so `parts[:keep]` matches `used[:keep]`; delete the old `estimated/minutes/story_word/minute_word/opening/full_text` lines that this replaces, and keep the later `create_briefing`, memory update and return exactly as they are, using `used`/`full_text`.)
- [ ] **Step 4: Run → PASS**, then the whole suite (`test_segments_and_assembly.py` must still pass; if a test asserts a fixed story count, pass `target_seconds=10_000` there).
- [ ] **Step 5: Commit** — `git commit -am "feat(composer): fit briefings to the 5-minute call budget; add wrap-up/idle/opt-out phrases"`

---

### Task 3: PCM pipeline — MP3 → 16 kHz PCM with prefetch

**Files:**
- Create: `newtalk/voice/pcm.py`, `newtalk/tests/fixtures/hello.mp3` (generated once)
- Modify: `newtalk/voice/tts_providers.py`, `requirements.txt` (add `miniaudio`)
- Test: `newtalk/tests/unit/test_pcm.py`

**Interfaces:**
- Produces: `mp3_to_pcm16(mp3: bytes, sample_rate: int) -> bytes` (mono s16le); `PcmTTS(inner, sample_rate=16000)` with `audio_format = "pcm16"`, `name = "pcm"`, `prefetch(text) -> None`, `close() -> None`, and the standard `synthesize_stream_cancellable(text, cancel)` yielding **100 ms PCM slices** (`sample_rate * 2 // 10` bytes). `tts_for(language, audio_format="mp3", sample_rate=16000)`: `"pcm16"` → `PcmTTS(FallbackTTS([EdgeTTSProvider(language)]), sample_rate)`.

- [ ] **Step 1: Install and create the fixture**

```bash
.venv/bin/pip install miniaudio && echo "miniaudio" >> requirements.txt
mkdir -p newtalk/tests/fixtures
.venv/bin/python - <<'EOF'
import asyncio, edge_tts
async def main():
    audio = bytearray()
    async for c in edge_tts.Communicate("Good morning. Here is your briefing.", "en-IN-NeerjaNeural").stream():
        if c["type"] == "audio": audio += c["data"]
    open("newtalk/tests/fixtures/hello.mp3", "wb").write(audio)
asyncio.run(main())
EOF
ls -l newtalk/tests/fixtures/hello.mp3
```
(If `miniaudio` has no wheel for this platform, use `av` (PyAV) instead and keep the same function signature.)

- [ ] **Step 2: Write the failing test**

```python
# newtalk/tests/unit/test_pcm.py
import asyncio
from pathlib import Path

import pytest

from newtalk.voice.pcm import PcmTTS, mp3_to_pcm16

MP3 = (Path(__file__).resolve().parents[1] / "fixtures" / "hello.mp3").read_bytes()


def test_decode_resamples_to_requested_rate():
    for rate in (8000, 16000):
        pcm = mp3_to_pcm16(MP3, rate)
        seconds = len(pcm) / (rate * 2)
        assert len(pcm) % 2 == 0 and 1.0 < seconds < 6.0


class FakeInner:
    audio_format = "mp3"

    def __init__(self):
        self.calls = []

    async def synthesize_stream_cancellable(self, text, cancel):
        self.calls.append(text)
        await asyncio.sleep(0.01)
        yield MP3[: len(MP3) // 2]
        yield MP3[len(MP3) // 2 :]


def test_streams_100ms_slices_and_honours_cancel():
    async def scenario():
        tts = PcmTTS(FakeInner(), sample_rate=16000)
        cancel = asyncio.Event()
        slices = [c async for c in tts.synthesize_stream_cancellable("hello", cancel)]
        assert slices and all(len(s) == 3200 for s in slices[:-1]) and len(slices[-1]) <= 3200
        cancel2 = asyncio.Event()
        got = []
        async for chunk in tts.synthesize_stream_cancellable("hello again", cancel2):
            got.append(chunk)
            cancel2.set()
        assert len(got) == 1

    asyncio.run(scenario())


def test_prefetch_renders_once_and_is_consumed():
    async def scenario():
        inner = FakeInner()
        tts = PcmTTS(inner, sample_rate=16000)
        tts.prefetch("next sentence")
        tts.prefetch("next sentence")  # idempotent
        await asyncio.sleep(0.2)
        assert inner.calls == ["next sentence"]
        slices = [c async for c in tts.synthesize_stream_cancellable("next sentence", asyncio.Event())]
        assert slices and inner.calls == ["next sentence"]  # no second synthesis
        tts.close()

    asyncio.run(scenario())
```

- [ ] **Step 3: Run → FAIL.**
- [ ] **Step 4: Implement**

```python
# newtalk/voice/pcm.py
from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator

logger = logging.getLogger(__name__)


def mp3_to_pcm16(mp3: bytes, sample_rate: int) -> bytes:
    import miniaudio

    decoded = miniaudio.decode(
        mp3, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=sample_rate
    )
    return decoded.samples.tobytes()


class PcmTTS:
    """Wraps an MP3 TTS provider for the phone line: decodes to PCM and prefetches the next chunk
    while the current one plays, so there is no synthesis gap between chunks."""

    audio_format = "pcm16"
    name = "pcm"

    def __init__(self, inner, sample_rate: int = 16000):
        self.inner = inner
        self.sample_rate = sample_rate
        self._slice_bytes = sample_rate * 2 // 10  # 100 ms
        self._prefetched: dict[str, asyncio.Task] = {}

    async def _render(self, text: str, cancel: asyncio.Event) -> bytes:
        mp3 = bytearray()
        async for chunk in self.inner.synthesize_stream_cancellable(text, cancel):
            mp3.extend(chunk)
        if cancel.is_set() or not mp3:
            return b""
        return await asyncio.to_thread(mp3_to_pcm16, bytes(mp3), self.sample_rate)

    def prefetch(self, text: str) -> None:
        if text not in self._prefetched:
            self._prefetched[text] = asyncio.create_task(self._render(text, asyncio.Event()))

    async def synthesize_stream_cancellable(
        self, text: str, cancel: asyncio.Event
    ) -> AsyncIterator[bytes]:
        pcm = b""
        task = self._prefetched.pop(text, None)
        if task is not None:
            try:
                pcm = await task
            except Exception as exc:
                logger.warning("prefetch failed (%s); synthesizing directly", exc)
        if not pcm:
            pcm = await self._render(text, cancel)
        for start in range(0, len(pcm), self._slice_bytes):
            if cancel.is_set():
                return
            yield pcm[start : start + self._slice_bytes]

    def close(self) -> None:
        for task in self._prefetched.values():
            task.cancel()
        self._prefetched.clear()
```

  In `tts_providers.py`: change `tts_for` to `def tts_for(language: str, audio_format: str = "mp3", sample_rate: int = 16000)` and add before the existing non-mp3 branch:

```python
    if audio_format == "pcm16":
        from newtalk.voice.pcm import PcmTTS

        return PcmTTS(FallbackTTS([EdgeTTSProvider(language)]), sample_rate)
```
- [ ] **Step 5: Session prefetch hook** (no new test here — Task 7's gapless test proves it). In `JiyaSession._run_briefing`, right after `await self.send_json({"type": "speaking", ...})` and before `await self._play_tts(sentence)`, add:

```python
            prefetch = getattr(self.tts, "prefetch", None)
            if prefetch is not None and idx + 1 < len(self.script_sentences):
                prefetch(self.script_sentences[idx + 1])  # synthesize the next chunk while this one plays
```
  and in `JiyaSession.stop()` add `close = getattr(self.tts, "close", None); close and close()`. MP3 providers have no `prefetch`/`close`, so the browser path is unchanged.
- [ ] **Step 6: Run → PASS**; run the full unit suite.
- [ ] **Step 7: Commit** — `git add newtalk/voice newtalk/tests/fixtures newtalk/tests/unit/test_pcm.py requirements.txt && git commit -m "feat(voice): PCM TTS pipeline with prefetch for the phone line"`

---

### Task 4: Paced playout, `PhoneLine`, `PhoneTransport`, simulator line

**Files:**
- Create: `newtalk/voice/phone_transport.py`, `newtalk/tests/unit/phone_harness.py`
- Test: `newtalk/tests/unit/test_phone_transport.py`

**Interfaces:**
- Consumes: `Clock`/`VirtualClock` (Task 1), `PHONE_LEAD_SECONDS`.
- Produces:
  - `FRAME_BYTES = 3200`.
  - `PhoneLine` Protocol: `sample_rate: int`; `async send_frame(pcm: bytes)`; `async send_mark(name: str)`; `async send_clear()`; `async hangup()`.
  - `PacedSender(line, clock, lead_s)`: `async write(pcm)`, `async mark(name)` (pads the tail to a whole frame, sends it, then asks the line for a mark), `interrupt()` **sync** (drops buffered audio and re-bases the timeline *immediately*, so no frame can leave after it), `async drain()` (returns when everything sent has finished playing).
  - `PhoneTransport(line, clock=None, lead_s=PHONE_LEAD_SECONDS)` implementing `VoiceTransport`: `bind(session)`; `send_audio(chunk)`; `send_event(payload)` (`speaking`→remember index and call `session.ack_started(index)` on the first audio of that chunk; `sentence_end`→`mark("s<idx>")`; `briefing_done`→`drain`; `call_end`→`drain` then `line.hangup()`; everything else ignored); sync `interrupt_now()` (sender interrupt + schedules `line.send_clear()`); `on_mark(name)` (records for metrics/diagnostics).
  - Test helpers in `phone_harness.py`: `SimLine(clock)` (records `(t, kind, payload)` in `.events`; helpers `frames_between(a, b)`, `times(kind)`, `to_wav(path)`), `ScriptedTTS(clock, synth_s=0.4, sec_per_char=0.06, rate=16000)`.

- [ ] **Step 1: Write the failing test**

```python
# newtalk/tests/unit/test_phone_transport.py
import asyncio

from newtalk.tests.unit.phone_harness import SimLine
from newtalk.voice.clock import VirtualClock
from newtalk.voice.phone_transport import FRAME_BYTES, PacedSender

SECOND = 16000 * 2  # bytes of 16 kHz mono PCM per second


def rig(lead=0.25):
    clock = VirtualClock()
    line = SimLine(clock)
    return clock, line, PacedSender(line, clock, lead)


def test_frames_are_exact_size_and_paced_in_real_time():
    async def scenario():
        clock, line, sender = rig()
        writer = asyncio.create_task(sender.write(bytes(SECOND * 3)))  # 3 s of audio
        await clock.advance(1.0)
        sent = line.frames_between(0, 1.0 + 1e-9)
        assert 10 <= sent <= 13, sent  # ~1 s + lead (0.25 s = 2-3 frames)
        assert all(n == FRAME_BYTES for _, k, n in line.events if k == "frame")
        await clock.advance(3.0)
        await writer
        assert len(line.times("frame")) == 30

    asyncio.run(scenario())


def test_interrupt_stops_frames_immediately_and_rebases_timeline():
    async def scenario():
        clock, line, sender = rig()
        writer = asyncio.create_task(sender.write(bytes(SECOND * 5)))
        await clock.advance(1.0)
        before = len(line.times("frame"))
        sender.interrupt()
        await clock.advance(2.0)
        assert len(line.times("frame")) == before  # nothing leaves after interrupt
        await writer  # the cancelled write returns cleanly
        await sender.write(bytes(FRAME_BYTES))  # new audio starts a fresh timeline
        assert len(line.times("frame")) == before + 1

    asyncio.run(scenario())


def test_mark_pads_the_tail_and_follows_all_audio():
    async def scenario():
        clock, line, sender = rig()
        await sender.write(bytes(FRAME_BYTES + 100))  # one frame + a partial tail
        await sender.mark("s0")
        kinds = [k for _, k, _ in line.events]
        assert kinds == ["frame", "frame", "mark"]

    asyncio.run(scenario())


def test_underrun_rebases_instead_of_bursting():
    async def scenario():
        clock, line, sender = rig()
        await sender.write(bytes(FRAME_BYTES))
        await clock.advance(5.0)  # long silence: the caller heard it all long ago
        t = clock.now()
        await sender.write(bytes(FRAME_BYTES * 2))
        assert all(abs(tt - t) < 0.01 for tt in line.times("frame")[1:])  # no catch-up sleeps

    asyncio.run(scenario())


def test_drain_waits_for_playout():
    async def scenario():
        clock, line, sender = rig()
        await sender.write(bytes(FRAME_BYTES * 2))  # 0.2 s, inside the lead so write() returns at once
        task = asyncio.create_task(sender.drain())
        await clock.advance(0.1)
        assert not task.done()
        await clock.advance(0.3)
        assert task.done()

    asyncio.run(scenario())
```

- [ ] **Step 2: Create `phone_harness.py` (shared test helpers)**

```python
# newtalk/tests/unit/phone_harness.py
from __future__ import annotations

import wave


class SimLine:
    sample_rate = 16000

    def __init__(self, clock):
        self.clock = clock
        self.events: list[tuple[float, str, object]] = []
        self._pcm: list[bytes] = []

    async def send_frame(self, pcm: bytes) -> None:
        self.events.append((self.clock.now(), "frame", len(pcm)))
        self._pcm.append(pcm)

    async def send_mark(self, name: str) -> None:
        self.events.append((self.clock.now(), "mark", name))

    async def send_clear(self) -> None:
        self.events.append((self.clock.now(), "clear", None))

    async def hangup(self) -> None:
        self.events.append((self.clock.now(), "hangup", None))

    def times(self, kind: str) -> list[float]:
        return [t for t, k, _ in self.events if k == kind]

    def frames_between(self, start: float, end: float) -> int:
        return sum(1 for t, k, _ in self.events if k == "frame" and start <= t < end)

    def to_wav(self, path: str) -> None:
        """What the caller would actually hear: frames play back-to-back; `clear` drops unplayed audio."""
        rate, out, play_end = self.sample_rate, bytearray(), 0.0
        frames = iter(self._pcm)
        for t, kind, payload in self.events:
            if kind == "frame":
                pcm = next(frames)
                if t > play_end:
                    out.extend(bytes(int((t - play_end) * rate) * 2))
                    play_end = t
                out.extend(pcm)
                play_end += len(pcm) / (rate * 2)
            elif kind == "clear":
                keep = int(t * rate) * 2
                if len(out) > keep:
                    del out[keep:]
                    play_end = t
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(bytes(out))


class ScriptedTTS:
    """Fake PCM TTS: synthesis takes `synth_s` of clock time, audio length is proportional to text."""

    audio_format = "pcm16"
    name = "scripted"

    def __init__(self, clock, synth_s: float = 0.4, sec_per_char: float = 0.06, rate: int = 16000):
        self.clock, self.synth_s, self.sec_per_char, self.rate = clock, synth_s, sec_per_char, rate
        self.spoken: list[str] = []
        self._prefetched: dict[str, object] = {}

    def prefetch(self, text: str) -> None:
        import asyncio

        self._prefetched.setdefault(text, asyncio.create_task(self._render(text)))

    async def _render(self, text: str) -> bytes:
        await self.clock.sleep(self.synth_s)
        seconds = max(0.5, len(text) * self.sec_per_char)
        return bytes(int(seconds * self.rate) * 2)

    async def synthesize_stream_cancellable(self, text, cancel):
        self.spoken.append(text)
        task = self._prefetched.pop(text, None)
        pcm = await task if task else await self._render(text)
        for start in range(0, len(pcm), 3200):
            if cancel.is_set():
                return
            yield pcm[start : start + 3200]

    def close(self) -> None:
        for task in self._prefetched.values():
            task.cancel()
```
  (`to_wav` is exercised by the simulator in Task 8; its contract is "frames play back-to-back in order, and a `clear` truncates audio that has not played yet". `ScriptedTTS` yields silence, so the WAV from this fake is silent — real audio comes from the `--realtime --real-tts` mode.)

- [ ] **Step 3: Run → FAIL** (`phone_transport` missing).
- [ ] **Step 4: Implement `phone_transport.py`**

```python
# newtalk/voice/phone_transport.py
from __future__ import annotations

import asyncio
import logging
from typing import Protocol

from newtalk.config.product import PHONE_LEAD_SECONDS
from newtalk.voice.clock import Clock, RealClock

logger = logging.getLogger(__name__)

FRAME_BYTES = 3200  # Exotel: 3200-100000 bytes, multiple of 320


class PhoneLine(Protocol):
    sample_rate: int

    async def send_frame(self, pcm: bytes) -> None: ...
    async def send_mark(self, name: str) -> None: ...
    async def send_clear(self) -> None: ...
    async def hangup(self) -> None: ...


class PacedSender:
    """Emits frames at real-time speed, at most `lead_s` ahead of what the caller has heard, so the
    server always knows (to within `lead_s`) which audio is still unplayed and can cancel it."""

    def __init__(self, line: PhoneLine, clock: Clock, lead_s: float = PHONE_LEAD_SECONDS):
        self.line = line
        self.clock = clock
        self.lead_s = lead_s
        self._frame_s = FRAME_BYTES / (2 * line.sample_rate)
        self._buf = bytearray()
        self._t0 = 0.0
        self._sent_s = 0.0
        self._epoch = 0

    def _playhead_end(self) -> float:
        return self._t0 + self._sent_s

    async def _emit(self, frame: bytes, epoch: int) -> bool:
        now = self.clock.now()
        if now > self._playhead_end():  # idle or underrun: everything sent has been heard
            self._t0, self._sent_s = now, 0.0
        wait = self._playhead_end() - now - self.lead_s
        if wait > 0:
            await self.clock.sleep(wait)
            if epoch != self._epoch:
                return False
        await self.line.send_frame(frame)
        self._sent_s += self._frame_s
        return True

    async def write(self, pcm: bytes) -> None:
        epoch = self._epoch
        self._buf.extend(pcm)
        while len(self._buf) >= FRAME_BYTES and epoch == self._epoch:
            frame = bytes(self._buf[:FRAME_BYTES])
            if not await self._emit(frame, epoch) or epoch != self._epoch:
                return
            del self._buf[:FRAME_BYTES]

    async def mark(self, name: str) -> None:
        epoch = self._epoch
        if self._buf:
            self._buf.extend(b"\x00" * ((-len(self._buf)) % FRAME_BYTES))
            await self.write(b"")
        if epoch == self._epoch:
            await self.line.send_mark(name)

    def interrupt(self) -> None:
        self._epoch += 1
        self._buf.clear()
        self._t0, self._sent_s = self.clock.now(), 0.0

    async def drain(self) -> None:
        if self._buf:
            self._buf.extend(b"\x00" * ((-len(self._buf)) % FRAME_BYTES))
            await self.write(b"")
        remaining = self._playhead_end() - self.clock.now()
        if remaining > 0:
            await self.clock.sleep(remaining)


class PhoneTransport:
    """Adapts a PhoneLine to the VoiceTransport protocol used by JiyaSession."""

    def __init__(self, line: PhoneLine, clock: Clock | None = None, lead_s: float = PHONE_LEAD_SECONDS):
        self.line = line
        self.clock = clock or RealClock()
        self.sender = PacedSender(line, self.clock, lead_s)
        self.session = None
        self.marks_seen: list[str] = []
        self._pending_idx: int | None = None
        self._clear_tasks: set[asyncio.Task] = set()

    def bind(self, session) -> None:
        self.session = session

    async def send_audio(self, chunk: bytes) -> None:
        if self._pending_idx is not None and self.session is not None:
            self.session.ack_started(self._pending_idx)
            self._pending_idx = None
        await self.sender.write(chunk)

    async def send_event(self, payload: dict) -> None:
        kind = payload.get("type")
        if kind == "speaking":
            self._pending_idx = payload["sentence_index"]
        elif kind == "sentence_end":
            await self.sender.mark(f"s{payload['sentence_index']}")
        elif kind == "briefing_done":
            await self.sender.drain()
        elif kind == "call_end":
            await self.sender.drain()
            await self.line.hangup()

    def interrupt_now(self) -> None:
        self.sender.interrupt()
        task = asyncio.get_running_loop().create_task(self.line.send_clear())
        self._clear_tasks.add(task)
        task.add_done_callback(self._clear_tasks.discard)

    def on_mark(self, name: str) -> None:
        self.marks_seen.append(name)
```
- [ ] **Step 5: Run → PASS** — `.venv/bin/python -m pytest newtalk/tests/unit/test_phone_transport.py -q` (if an off-by-one-frame assertion differs because of virtual-time ordering, widen the tolerance by one frame; do not change the semantics).
- [ ] **Step 6: Commit** — `git add newtalk/voice/phone_transport.py newtalk/tests/unit/phone_harness.py newtalk/tests/unit/test_phone_transport.py && git commit -m "feat(voice): paced phone transport with immediate interrupt"`

---

### Task 5: Backchannel-aware barge-in policy and session wiring

**Files:**
- Create: `newtalk/voice/barge_in.py`
- Modify: `newtalk/voice/session.py`, `newtalk/voice/stt_client.py`
- Test: `newtalk/tests/unit/test_barge_in.py`

**Interfaces:**
- Consumes: `classify_utterance`, `ACK` (`newtalk/voice/intents.py`).
- Produces:
  - `Decision` enum: `HOLD`, `INTERRUPT`, `DISMISS`.
  - `is_backchannel(text) -> bool` — true when every token is a filler/noise token (`uh, um, umm, uhh, er, ah, aa, aah, oh, arre`) or `classify_utterance(text) == ACK`.
  - `BargeInPolicy(vad_hold_s=0.8)`: `active: bool`; `on_vad_start(now)`; `on_interim(text, now) -> Decision`; `tick(now) -> Decision`; `on_final(text, now) -> Decision`; `reset()`.
    Semantics: `on_interim` → `HOLD` for backchannel-only text, else `INTERRUPT` the first time per utterance (then `HOLD`); `tick` → `INTERRUPT` once when VAD has been active ≥ `vad_hold_s` without words; `on_final` → `DISMISS` if the whole utterance was backchannel **and Jiya was never interrupted**, `HOLD` if she was already interrupted, otherwise `INTERRUPT`; every `on_final` ends the utterance.
  - `JiyaSession` new methods: `on_vad_start()`, `on_interim(text)`, `on_final(text)` (all **sync**, safe to call from the STT callbacks or a test) and constructor args `barge_policy: BargeInPolicy | None = None`, `stt_sample_rate: int = 16000`. Without a policy they behave exactly like today (`on_vad_start` → `speech_started()`, `on_interim` no-op, `on_final` → queue the transcript).
  - `speech_started()` becomes idempotent per interruption and calls `transport.interrupt_now()` when the transport has it.
  - `stt_url(language, sample_rate=16000)` and `DeepgramSTTClient(language, sample_rate=16000)`.

- [ ] **Step 1: Write the failing tests**

```python
# newtalk/tests/unit/test_barge_in.py
import pytest

from newtalk.voice.barge_in import BargeInPolicy, Decision, is_backchannel


@pytest.mark.parametrize("text", ["hmm", "haan", "ok", "uh", "umm hmm", "achha ok", "ठीक है", "yeah", "mm-hmm"])
def test_backchannels(text):
    assert is_backchannel(text)


@pytest.mark.parametrize("text", ["ruko", "next", "what is FII", "ok go on", "dobara bolo", "hmm but why"])
def test_not_backchannels(text):
    assert not is_backchannel(text)


def test_filler_alone_never_interrupts_and_final_is_dismissed():
    p = BargeInPolicy(vad_hold_s=0.8)
    p.on_vad_start(0.0)
    assert p.on_interim("hmm", 0.2) is Decision.HOLD
    assert p.tick(0.5) is Decision.HOLD
    assert p.on_final("hmm", 0.6) is Decision.DISMISS
    assert not p.active


def test_real_word_interrupts_once():
    p = BargeInPolicy()
    p.on_vad_start(0.0)
    assert p.on_interim("ruko", 0.3) is Decision.INTERRUPT
    assert p.on_interim("ruko ek minute", 0.5) is Decision.HOLD  # already interrupted
    assert p.on_final("ruko ek minute", 0.9) is Decision.HOLD


def test_vad_without_words_interrupts_after_hold():
    p = BargeInPolicy(vad_hold_s=0.8)
    p.on_vad_start(1.0)
    assert p.tick(1.5) is Decision.HOLD
    assert p.tick(1.81) is Decision.INTERRUPT
    assert p.tick(2.5) is Decision.HOLD  # only once per utterance


def test_final_with_words_but_no_interim_interrupts():
    p = BargeInPolicy()
    p.on_vad_start(0.0)
    assert p.on_final("what is FII", 0.4) is Decision.INTERRUPT


def test_filler_then_real_words_interrupts():
    p = BargeInPolicy()
    p.on_vad_start(0.0)
    assert p.on_interim("ok", 0.2) is Decision.HOLD
    assert p.on_interim("ok but why", 0.5) is Decision.INTERRUPT


def test_new_utterance_resets_state():
    p = BargeInPolicy()
    p.on_vad_start(0.0)
    p.on_interim("ruko", 0.1)
    p.on_final("ruko", 0.5)
    p.on_vad_start(3.0)
    assert p.on_interim("next", 3.2) is Decision.INTERRUPT
```

- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement `barge_in.py`**

```python
# newtalk/voice/barge_in.py
from __future__ import annotations

import re
from enum import Enum

from newtalk.voice.intents import ACK, classify_utterance

_NOISE = {"uh", "uhh", "um", "umm", "er", "ah", "aa", "aah", "oh", "arre", "mm", "hmm", "hm", "mhm"}
_TOKEN = re.compile(r"[\wऀ-ॿ']+", re.UNICODE)


class Decision(Enum):
    HOLD = "hold"
    INTERRUPT = "interrupt"
    DISMISS = "dismiss"


def is_backchannel(text: str) -> bool:
    tokens = [t for t in _TOKEN.findall(text.lower())]
    if not tokens:
        return True
    if all(t in _NOISE for t in tokens):
        return True
    return classify_utterance(text) == ACK


class BargeInPolicy:
    """Decides whether the caller is really taking the floor.

    Fillers ("hmm", "haan", "ok") are listening noises: Jiya keeps talking. Real words, or speech-like
    activity lasting `vad_hold_s` with no words yet, make her stop.
    """

    def __init__(self, vad_hold_s: float = 0.8):
        self.vad_hold_s = vad_hold_s
        self.active = False
        self._started = 0.0
        self._interrupted = False

    def reset(self) -> None:
        self.active = False
        self._interrupted = False

    def on_vad_start(self, now: float) -> None:
        if not self.active:
            self.active = True
            self._started = now
            self._interrupted = False

    def _interrupt_once(self) -> Decision:
        if self._interrupted:
            return Decision.HOLD
        self._interrupted = True
        return Decision.INTERRUPT

    def on_interim(self, text: str, now: float) -> Decision:
        self.on_vad_start(now)
        if is_backchannel(text):
            return Decision.HOLD
        return self._interrupt_once()

    def tick(self, now: float) -> Decision:
        if self.active and not self._interrupted and now - self._started >= self.vad_hold_s:
            return self._interrupt_once()
        return Decision.HOLD

    def on_final(self, text: str, now: float) -> Decision:
        was_interrupted = self._interrupted
        self.reset()
        if was_interrupted:
            return Decision.HOLD
        return Decision.DISMISS if is_backchannel(text) else Decision.INTERRUPT
```

- [ ] **Step 4: Run → PASS** (`.venv/bin/python -m pytest newtalk/tests/unit/test_barge_in.py -q`).

- [ ] **Step 5: Wire it into `session.py`** — constructor gets `barge_policy=None, stt_sample_rate=16000` (store `self.barge_policy`, pass `sample_rate=stt_sample_rate` to `DeepgramSTTClient`). Add:

```python
    # ── speech events (called by the STT loop, a transport, or a test) ───────────
    def on_vad_start(self) -> None:
        self._user_activity_at = self._clock.now()
        if self.barge_policy is None:
            self.speech_started()
            return
        self.barge_policy.on_vad_start(self._clock.now())
        if self._barge_watch is None or self._barge_watch.done():
            self._barge_watch = asyncio.get_running_loop().create_task(self._watch_vad())

    async def _watch_vad(self) -> None:
        while self.running and self.barge_policy is not None and self.barge_policy.active:
            await self._clock.sleep(0.05)
            if self.barge_policy.tick(self._clock.now()) is Decision.INTERRUPT:
                self.speech_started()
                return

    def on_interim(self, text: str) -> None:
        if self.barge_policy is None or not text.strip():
            return
        self._user_activity_at = self._clock.now()
        if self._is_echo(text):  # Jiya's own voice leaking back into the mic
            return
        if self.barge_policy.on_interim(text, self._clock.now()) is Decision.INTERRUPT:
            self.speech_started()

    def on_final(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self._user_activity_at = self._clock.now()
        if self.barge_policy is not None:
            decision = self.barge_policy.on_final(text, self._clock.now())
            if decision is Decision.DISMISS:
                if self.metrics:
                    self.metrics.backchannels += 1
                return
            if decision is Decision.INTERRUPT:
                self.speech_started()
        self.transcript_queue.put_nowait(text)
```
  Add `from newtalk.voice.barge_in import BargeInPolicy, Decision`, init `self._barge_watch = None`, `self._user_activity_at = 0.0`, `self.metrics = None` (Task 7 sets it), and replace `speech_started` with the idempotent version:

```python
    def speech_started(self):
        """The caller took the floor: stop audio now; resume later if no words follow."""
        if not self.running:
            return
        now = self._clock.now()
        already = self.tts_cancel.is_set()
        self.tts_cancel.set()
        interrupt = getattr(self.transport, "interrupt_now", None)
        if interrupt is not None:
            interrupt()
        self._barge_deadline = now + self.timings.barge_resume_s
        if already:
            return
        if self.metrics:
            self.metrics.note_interrupt(now)
        if self.prefetch_window is not None and not self.qa_mode:
            elapsed = now - self._started_at
            base = max(self._started_idx, 0)
            self.current_sentence_idx = base if elapsed < 2.5 else base + 1
        asyncio.get_running_loop().create_task(self.send_json({"type": "flush"}))
```
  In `_stt_loop` replace the two Deepgram callbacks with:

```python
            def on_speech_started():
                loop.call_soon_threadsafe(self.on_vad_start)

            def on_transcript(text: str, is_final: bool):
                if text.strip():
                    loop.call_soon_threadsafe(self.on_final if is_final else self.on_interim, text.strip())
```
  In `stt_client.py`: `def stt_url(language="en", sample_rate=16000)` uses `f"&sample_rate={sample_rate}"`; `DeepgramSTTClient.__init__(self, api_key=None, language="en", sample_rate=16000)` stores it and `transcribe_stream` calls `stt_url(self.language, self.sample_rate)`.

- [ ] **Step 6: Run the whole suite** — `.venv/bin/python -m pytest newtalk/tests/unit -q` → PASS (existing browser/intent tests prove the no-policy path is unchanged).
- [ ] **Step 7: Commit** — `git add newtalk/voice newtalk/tests/unit/test_barge_in.py && git commit -m "feat(voice): backchannel-aware barge-in policy wired into the session"`

---

### Task 6: Call limits, graceful closing, silence handling, DTMF opt-out

**Files:** Modify `newtalk/voice/session.py`; Test: `newtalk/tests/unit/test_phone_engine.py` (first half — rig + limit/idle tests).

**Interfaces:**
- Consumes: `SessionTimings`, `phrases["wrapup"|"idle_prompt"|"idle_goodbye"|"stop_ack"|"goodbye"]`, `PhoneTransport`, `SimLine`, `ScriptedTTS`.
- Produces on `JiyaSession`: constructor arg `on_opt_out: Callable[[], Awaitable[None]] | None = None`; `async on_dtmf(digit: str)` (`"9"` → call `on_opt_out`, say `stop_ack`, end); internal `_close_call(phrase_key, reason)` (idempotent; speaks the phrase, sends `goodbye` then `call_end`, sets `running=False`, records `metrics.ended_reason`); `_call_limit_watch()` (sets `self._wrapup` at `timings.wrapup_s`, hard-stops at `timings.call_max_s`); `_idle_watch()` (Q&A-mode silence: one prompt after `idle_prompt_s`, goodbye after a further `idle_goodbye_s`; user activity resets it). The existing "user said bye" path in `_handle_user_speech` must call `_close_call("goodbye", "user_goodbye")`.

- [ ] **Step 1: Write the rig and failing tests**

```python
# newtalk/tests/unit/test_phone_engine.py
import asyncio
from types import SimpleNamespace

import pytest

from newtalk.db.repository import NewTalkRepository
from newtalk.tests.unit.phone_harness import ScriptedTTS, SimLine
from newtalk.voice import session as session_mod
from newtalk.voice.barge_in import BargeInPolicy
from newtalk.voice.clock import VirtualClock
from newtalk.voice.phone_transport import PhoneTransport
from newtalk.voice.timings import SessionTimings

SENTENCE = "Sensex fell about two hundred points today as foreign investors sold IT stocks across the board. "


def build_rig(timings=None, sentences=8, language="en"):
    repo = NewTalkRepository("sqlite:///:memory:")
    repo.create_tables()
    user = repo.create_user(auth_provider="invite")
    repo.upsert_profile(user.id, call_name="Asha", interests=["tech"], language=language, call_time="07:30")
    script = "\n\n".join(f"{SENTENCE}Story {i} has more detail." for i in range(sentences))
    briefing = repo.create_briefing(script, 120, story_count=sentences, user_id=user.id)
    clock = VirtualClock()
    line = SimLine(clock)
    transport = PhoneTransport(line, clock)
    tts = ScriptedTTS(clock)
    opted_out = []

    async def on_opt_out():
        opted_out.append(True)

    session = session_mod.JiyaSession(
        transport, repo, user_id=user.id, language=language, call_name="Asha", tts=tts,
        external_stt=True, prefetch_window=2, min_chunk_chars=150, clock=clock,
        timings=timings or SessionTimings(), barge_policy=BargeInPolicy(0.8), on_opt_out=on_opt_out,
    )
    transport.bind(session)
    session.briefing = briefing
    return SimpleNamespace(repo=repo, clock=clock, line=line, transport=transport, tts=tts,
                           session=session, opted_out=opted_out)


async def start(rig):
    rig.stt = asyncio.create_task(rig.session._stt_loop())
    rig.briefing_task = asyncio.create_task(rig.session._run_briefing())
    rig.session._briefing_task = rig.briefing_task
    rig.limits = asyncio.create_task(rig.session._call_limit_watch())
    rig.idle = asyncio.create_task(rig.session._idle_watch())
    await rig.clock.advance(0.01)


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
        assert rig.clock.now() <= 91.0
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
        await rig.session.on_dtmf("9")
        await rig.clock.advance(15.0)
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
```

- [ ] **Step 2: Run → FAIL** (`on_opt_out`, `_call_limit_watch`, `_idle_watch`, `on_dtmf` missing).
- [ ] **Step 3: Implement in `session.py`.** Constructor: `on_opt_out=None`; state `self._wrapup = False; self._closing = False; self._user_activity_at = 0.0; self._last_audio_end = 0.0`. Add:

```python
    async def _close_call(self, phrase_key: str, reason: str) -> None:
        if self._closing or not self.running:
            return
        self._closing = True
        self._answering = True  # parks the briefing loop so nothing overlaps the closing line
        line = self.phrases[phrase_key].format(name=self.call_name or "")
        await self.send_json({"type": "goodbye", "text": line})
        await self._play_tts(line)
        await self.send_json({"type": "call_end"})
        if self.metrics:
            self.metrics.ended_reason = reason
        self.running = False

    async def on_dtmf(self, digit: str) -> None:
        if digit == "9" and not self._closing:
            if self.on_opt_out is not None:
                await self.on_opt_out()
            self.tts_cancel.set()
            interrupt = getattr(self.transport, "interrupt_now", None)
            if interrupt is not None:
                interrupt()
            await self._close_call("stop_ack", "opt_out_dtmf")

    async def _call_limit_watch(self) -> None:
        t = self.timings
        if not t.call_max_s:
            return
        await self._clock.sleep(t.wrapup_s or t.call_max_s)
        if t.wrapup_s:
            self._wrapup = True
            await self._clock.sleep(max(0.0, t.call_max_s - t.wrapup_s))
        if self.running and not self._closing:
            if self.metrics:
                self.metrics.ended_reason = "max_duration"
            self._closing = True
            await self.send_json({"type": "call_end"})
            self.running = False

    async def _idle_watch(self) -> None:
        t = self.timings
        prompted_at: float | None = None
        while self.running:
            await self._clock.sleep(0.25)
            now = self._clock.now()
            if not self.qa_mode or self._answering or self._closing:
                prompted_at = None
                self._last_audio_end = now
                continue
            quiet_since = max(self._last_audio_end, self._user_activity_at)
            if prompted_at is not None and self._user_activity_at > prompted_at:
                prompted_at = None
            if prompted_at is None and now - quiet_since >= t.idle_prompt_s:
                prompted_at = now
                await self._play_tts(self.phrases["idle_prompt"])
                self._last_audio_end = self._clock.now()
            elif prompted_at is not None and now - max(quiet_since, prompted_at) >= t.idle_goodbye_s:
                await self._close_call("idle_goodbye", "idle")
```
  Wiring: in `_play_tts` wrap the body in `try/finally` setting `self._last_audio_end = self._clock.now()` and (when `self.metrics`) call `self.metrics.note_audio(self._clock.now())` on the first chunk. In `_run_briefing`: add `and not self._wrapup` to the `while` condition; after the loop add `if self._wrapup and self.running: await self._close_call("wrapup", "wrapup"); return`. In `_handle_user_speech`: replace the `_is_goodbye` branch body with `await self._close_call("goodbye", "user_goodbye"); return`, and after the answer is spoken add `if self._wrapup: await self._close_call("wrapup", "wrapup")`. In the `_stt_loop`/`start()` paths that run for real calls, create the two watch tasks (`_call_limit_watch`, `_idle_watch`) next to the consumer and cancel them in `finally`; Part 4's Exotel handler does the same. Also call `getattr(self.tts, "close", lambda: None)()` in `stop()`.
- [ ] **Step 4: Run → PASS** — `.venv/bin/python -m pytest newtalk/tests/unit/test_phone_engine.py -q`, then the full suite.
- [ ] **Step 5: Commit** — `git add newtalk/voice/session.py newtalk/tests/unit/test_phone_engine.py && git commit -m "feat(voice): 5-minute cap with wrap-up, idle handling, DTMF opt-out"`

---

### Task 7: Barge-in, filler and gapless behaviour on the simulated line

**Files:** Test: append to `newtalk/tests/unit/test_phone_engine.py`; Modify `session.py` only if a test exposes a bug (fix the bug, not the test).

**Interfaces:** Consumes everything above. Produces the behavioural proof of the spec's success criteria.

- [ ] **Step 1: Add the tests**

```python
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
```
- [ ] **Step 2: Run** — `.venv/bin/python -m pytest newtalk/tests/unit/test_phone_engine.py -q`. For every failure, find the root cause in `session.py`/`phone_transport.py` and fix the code. Typical culprits: `speech_started` being called while `tts_cancel` was already set by a command (keep it idempotent), the loop's false-alarm clear in `_run_briefing` racing the policy hold, `_started_at` not updated by `ack_started`, a chunk that finished exactly at the interrupt.
- [ ] **Step 3: Run the entire suite** → PASS.
- [ ] **Step 4: Commit** — `git commit -am "test(voice): barge-in, fillers, pause, echo and gapless playback on the simulated line"`

---

### Task 8: Metrics and the offline call simulator

**Files:**
- Create: `newtalk/voice/metrics.py`, `scripts/simulate_call.py`
- Modify: `newtalk/voice/session.py` (metrics hooks already referenced in Tasks 5–6)
- Test: `newtalk/tests/unit/test_call_metrics.py`

**Interfaces:**
- Produces: `CallMetrics(user_id, attempt_id=None)` with `started_at`, `first_audio_s`, `barge_in_ms: list[float]`, `answer_latency_ms: list[float]`, `backchannels: int`, `commands: int`, `ended_reason: str | None`; methods `note_vad(t)`, `note_interrupt(t)`, `note_final(t)`, `note_audio(t)`, `to_dict(duration_s)`; `emit_metrics(metrics, duration_s, path=None)` appends one JSON line to `logs/call_metrics.jsonl` (path override for tests). Semantics: `barge_in_ms` = time from the VAD start to the interrupt; `answer_latency_ms` = from the final transcript to the first audio afterwards; `first_audio_s` = first audio after call start.

- [ ] **Step 1: Failing test**

```python
# newtalk/tests/unit/test_call_metrics.py
import json

from newtalk.voice.metrics import CallMetrics, emit_metrics


def test_metrics_math_and_jsonl(tmp_path):
    m = CallMetrics(user_id=7, started_at=100.0)
    m.note_audio(101.2)
    assert round(m.first_audio_s, 2) == 1.2
    m.note_vad(110.0)
    m.note_interrupt(110.3)
    m.note_final(111.0)
    m.note_audio(112.4)
    assert [round(x) for x in m.barge_in_ms] == [300] and [round(x) for x in m.answer_latency_ms] == [1400]
    m.backchannels = 2
    m.ended_reason = "wrapup"
    path = tmp_path / "m.jsonl"
    emit_metrics(m, duration_s=290.0, path=path)
    row = json.loads(path.read_text().splitlines()[0])
    assert row["user_id"] == 7 and row["backchannels"] == 2 and row["duration_s"] == 290.0
    assert row["ended_reason"] == "wrapup" and row["barge_in_ms"] == [300.0]
```
- [ ] **Step 2: Run → FAIL.**
- [ ] **Step 3: Implement**

```python
# newtalk/voice/metrics.py
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CallMetrics:
    user_id: int | None
    attempt_id: int | None = None
    started_at: float = 0.0
    first_audio_s: float | None = None
    barge_in_ms: list[float] = field(default_factory=list)
    answer_latency_ms: list[float] = field(default_factory=list)
    backchannels: int = 0
    commands: int = 0
    ended_reason: str | None = None
    _vad_t: float | None = None
    _final_t: float | None = None

    def note_vad(self, t: float) -> None:
        self._vad_t = t

    def note_interrupt(self, t: float) -> None:
        if self._vad_t is not None:
            self.barge_in_ms.append(round((t - self._vad_t) * 1000, 1))
            self._vad_t = None

    def note_final(self, t: float) -> None:
        self._final_t = t

    def note_audio(self, t: float) -> None:
        if self.first_audio_s is None:
            self.first_audio_s = t - self.started_at
        if self._final_t is not None:
            self.answer_latency_ms.append(round((t - self._final_t) * 1000, 1))
            self._final_t = None

    def to_dict(self, duration_s: float) -> dict:
        return {
            "user_id": self.user_id, "attempt_id": self.attempt_id, "duration_s": duration_s,
            "first_audio_s": self.first_audio_s, "barge_in_ms": self.barge_in_ms,
            "answer_latency_ms": self.answer_latency_ms, "backchannels": self.backchannels,
            "commands": self.commands, "ended_reason": self.ended_reason,
        }


def emit_metrics(metrics: CallMetrics, duration_s: float, path: Path | None = None) -> None:
    target = path or Path(__file__).resolve().parents[2] / "logs" / "call_metrics.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a") as handle:
        handle.write(json.dumps(metrics.to_dict(duration_s)) + "\n")
```
  Session hooks: constructor arg `metrics: CallMetrics | None = None` (set `self.metrics`; set `metrics.started_at = self._clock.now()` at construction); in `on_vad_start` call `self.metrics.note_vad(now)` when present; in `on_final` call `self.metrics.note_final(now)`; in `_handle_command` increment `self.metrics.commands` when a command is handled.
- [ ] **Step 4: Simulator script** — `scripts/simulate_call.py` runs the Task 6 rig (move `build_rig`/`start` from the test module into `newtalk/tests/unit/phone_harness.py` as `build_rig`/`start`, and import them in both places) against a scenario file:

```json
[{"at": 5.0, "do": "vad"}, {"at": 5.2, "do": "interim", "text": "ruko"}, {"at": 5.6, "do": "final", "text": "ruko ek minute"},
 {"at": 9.0, "do": "vad"}, {"at": 9.1, "do": "interim", "text": "hmm"}, {"at": 9.5, "do": "final", "text": "hmm"},
 {"at": 30.0, "do": "dtmf", "digit": "9"}]
```
  CLI: `.venv/bin/python scripts/simulate_call.py --scenario scenarios/barge.json --seconds 45 --wav /tmp/heard.wav` prints a timeline (frames/marks/clears/hangup with timestamps) plus the metrics dict, and writes the WAV of what the caller would hear (silence-filled because the simulator's TTS is scripted). Add `--realtime --real-tts` to run on `RealClock` with `PcmTTS(EdgeTTSProvider)` so the owner can **listen** to real pacing and barge-in artefacts through `heard.wav` (needs internet; takes as long as the scenario). Scenario steps are applied by `session.on_vad_start()`, `on_interim(text)`, `on_final(text)`, `await session.on_dtmf(digit)` at their `at` times.
- [ ] **Step 5: Run** the new test + the whole suite → PASS; run the simulator once in virtual mode and once in `--realtime --real-tts` mode; listen to `heard.wav` and confirm: no gap > ~0.3 s between chunks, speech stops at the interruption, "hmm" does not cut her off.
- [ ] **Step 6: Commit** — `git add newtalk/voice/metrics.py newtalk/voice/session.py scripts/simulate_call.py newtalk/tests/unit && git commit -m "feat(voice): call metrics and offline call simulator"`

---

### Task 9: Docs and hand-off

- [ ] **Step 1:** In `CLAUDE.md` add a "Phone voice engine" subsection: `PhoneLine` → `PhoneTransport`/`PacedSender`, `BargeInPolicy` rules, `SessionTimings`, `VirtualClock` testing pattern, `scripts/simulate_call.py` usage, and the invariant "all session timing goes through `self._clock`".
- [ ] **Step 2:** Confirm the spec's section 1 already says "silent within 400 ms of the first interim transcript containing a real word (and within ~0.9 s of word-less speech-like noise)"; if you changed `vad_hold_s`, update that number there.
- [ ] **Step 3:** Run `.venv/bin/python -m pytest newtalk/tests/unit -q` → PASS. Commit — `git commit -am "docs: phone voice engine"`

---

## Definition of done
- [ ] Full unit suite green; no test uses the network or the real DB (only the one-time fixture generation did).
- [ ] The behavioural tests in Task 7 pass: real-word barge-in ≤ 400 ms, fillers never cut her off, VAD-only hold, pause/resume, echo ignored, gapless with 0.7 s TTS, first-chunk interrupt safe.
- [ ] Task 6 tests pass: wrap-up by `wrapup_s`, hang-up by `call_max_s`, idle prompt→goodbye, DTMF 9, user goodbye.
- [ ] `scripts/simulate_call.py` runs in both modes; the real-TTS WAV was listened to and the owner's notes on pacing/voice are recorded in the PR/commit message.
- [ ] Browser call (`/app/call.html`) still works end-to-end manually (it shares `JiyaSession`).
- [ ] `grep -n "loop.time()\|asyncio.sleep(" newtalk/voice/session.py` shows no timing calls outside the clock abstraction.

## Hand-off to Part 4
- Part 4 implements a concrete `PhoneLine` (`ExotelLine`) whose `send_frame` base64-encodes into `{"event":"media",...}`, `send_mark`/`send_clear` map to Exotel's `mark`/`clear`, `hangup` closes the socket; inbound `media` → `session.feed_audio(pcm)`, `mark` → `PhoneTransport.on_mark`, `dtmf` → `session.on_dtmf`, `stop` → `session.stop()`.
- It builds the session with `tts=tts_for(language, "pcm16", sample_rate)`, `stt_sample_rate=sample_rate`, `timings=SessionTimings(call_max_s=CALL_MAX_SECONDS, wrapup_s=CALL_WRAPUP_SECONDS)`, `barge_policy=BargeInPolicy()`, `metrics=CallMetrics(...)`, and starts `_stt_loop`, `_run_briefing`, `_call_limit_watch`, `_idle_watch`.
- Known tuning to do with real calls: `PHONE_LEAD_SECONDS` (0.25), `vad_hold_s` (0.8), Deepgram `endpointing`/`utterance_end_ms`, whether to resume mid-chunk at sentence granularity, and measured words-per-minute for `CALL_TARGET_SECONDS`.
