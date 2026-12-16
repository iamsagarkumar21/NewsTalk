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
