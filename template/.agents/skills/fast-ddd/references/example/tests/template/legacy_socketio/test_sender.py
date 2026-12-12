from asyncio import Event

import pytest
from fast_ddd.serialization import JsonValue

from .contract import Notification
from .sender import LegacySender, managed_redis


async def test_redis_manager_keeps_one_pool_and_subscription() -> None:
    async with managed_redis("redis://localhost", "example") as manager:
        redis = manager.redis
        pubsub = manager.pubsub
        assert redis is not None
        assert pubsub is not None
        manager._redis_connect()
        assert manager.redis is redis
        assert manager.pubsub is pubsub


async def test_sender_rejects_empty_room_and_stops_waiting_on_a_stall() -> None:
    class Stalled:
        async def emit(self, event: str, data: JsonValue, *, namespace: str, room: str) -> None:
            assert (event, namespace, room) == ("recordChanged", "/legacy", "41")
            assert data == {"updateId": "change", "details": {"legacy_note": "Ready"}}
            await Event().wait()

    sender = LegacySender(Stalled(), timeout=0.01)
    with pytest.raises(ValueError, match="room"):
        await sender(Notification("", "change", "Ready"))
    with pytest.raises(TimeoutError):
        await sender(Notification("41", "change", "Ready"))
