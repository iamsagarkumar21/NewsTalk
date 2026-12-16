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
