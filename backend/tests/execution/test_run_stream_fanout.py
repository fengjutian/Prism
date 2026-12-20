"""Run event fanout across replicas via Redis pub/sub."""

from __future__ import annotations

import asyncio

import fakeredis.aioredis

from app.services.execution.run_stream import RunHub


def test_memory_hub_publishes_to_local_subscribers():
    async def scenario() -> None:
        hub = RunHub()
        channel = hub.create("run-local")
        queue = channel.subscribe()
        channel.publish({"type": "delta", "text": "hi"})
        assert await asyncio.wait_for(queue.get(), timeout=1) == {"type": "delta", "text": "hi"}
        await hub.close_all()

    asyncio.run(scenario())


def test_redis_hub_fans_out_delta_to_another_replica():
    async def scenario() -> None:
        server = fakeredis.FakeServer()
        client_a = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
        client_b = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
        hub_a = RunHub(backend="redis", redis_url="redis://unused", redis_client=client_a)
        hub_b = RunHub(backend="redis", redis_url="redis://unused", redis_client=client_b)
        await hub_a.start()
        await hub_b.start()
        try:
            channel_b = hub_b.attach("run-remote")
            queue = channel_b.subscribe()
            channel_a = hub_a.create("run-remote")
            channel_a.publish({"type": "delta", "text": "from-a"})
            event = await asyncio.wait_for(queue.get(), timeout=2)
            assert event == {"type": "delta", "text": "from-a"}
        finally:
            await hub_a.close_all()
            await hub_b.close_all()

    asyncio.run(scenario())
