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
