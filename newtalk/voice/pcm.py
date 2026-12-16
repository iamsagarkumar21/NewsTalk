from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator

logger = logging.getLogger(__name__)


def mp3_to_pcm16(mp3: bytes, sample_rate: int) -> bytes:
    import miniaudio

    decoded = miniaudio.decode(
        mp3,
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=1,
        sample_rate=sample_rate,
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
            self._prefetched[text] = asyncio.create_task(
                self._render(text, asyncio.Event())
            )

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
