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
