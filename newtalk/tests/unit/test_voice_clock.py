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
