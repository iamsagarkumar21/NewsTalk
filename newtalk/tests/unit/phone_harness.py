from __future__ import annotations

import wave


class SimLine:
    sample_rate = 16000

    def __init__(self, clock):
        self.clock = clock
        self.origin = clock.now()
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
            t -= self.origin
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


SENTENCE = "Sensex fell about two hundred points today as foreign investors sold IT stocks across the board. "


def build_rig(timings=None, sentences=8, language="en", clock=None, tts=None, metrics=None):
    """A JiyaSession wired to a SimLine + ScriptedTTS on a VirtualClock (no network, in-memory DB)."""
    from types import SimpleNamespace

    from newtalk.db.repository import NewTalkRepository
    from newtalk.voice import session as session_mod
    from newtalk.voice.barge_in import BargeInPolicy
    from newtalk.voice.clock import VirtualClock
    from newtalk.voice.phone_transport import PhoneTransport
    from newtalk.voice.timings import SessionTimings

    repo = NewTalkRepository("sqlite:///:memory:")
    repo.create_tables()
    user = repo.create_user(auth_provider="invite")
    repo.upsert_profile(user.id, call_name="Asha", interests=["tech"], language=language, call_time="07:30")
    script = "\n\n".join(f"{SENTENCE}Story {i} has more detail." for i in range(sentences))
    briefing = repo.create_briefing(script, 120, story_count=sentences, user_id=user.id)
    clock = clock or VirtualClock()
    line = SimLine(clock)
    transport = PhoneTransport(line, clock)
    tts = tts or ScriptedTTS(clock)
    opted_out = []

    async def on_opt_out():
        opted_out.append(True)

    session = session_mod.JiyaSession(
        transport, repo, user_id=user.id, language=language, call_name="Asha", tts=tts,
        external_stt=True, prefetch_window=2, min_chunk_chars=150, clock=clock,
        timings=timings or SessionTimings(), barge_policy=BargeInPolicy(0.8), on_opt_out=on_opt_out,
        metrics=metrics,
    )
    transport.bind(session)
    session.briefing = briefing
    return SimpleNamespace(repo=repo, clock=clock, line=line, transport=transport, tts=tts,
                           session=session, opted_out=opted_out)


async def start(rig):
    import asyncio

    rig.stt = asyncio.create_task(rig.session._stt_loop())
    rig.briefing_task = asyncio.create_task(rig.session._run_briefing())
    rig.session._briefing_task = rig.briefing_task
    rig.limits = asyncio.create_task(rig.session._call_limit_watch())
    rig.idle = asyncio.create_task(rig.session._idle_watch())
    if hasattr(rig.clock, "advance"):  # virtual clock; a real clock just runs
        await rig.clock.advance(0.01)
