import pytest
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from .stream import GROUP, KEY, Delivery, Stream


async def test_group_history_and_approved_recreation(client: Redis) -> None:
    first, second = Stream(client, "first"), Stream(client, "second")
    await client.xadd(KEY, {"eventName": "historical"})
    await first.ensure_group()
    assert await first.read() is None
    entry = await client.xadd(KEY, {"eventName": "pending"})
    delivery = await first.read()
    assert delivery is not None
    assert delivery == Delivery(entry, {"eventName": "pending"}, 1)

    unread = await client.xadd(KEY, {"eventName": "unread"})
    await second.ensure_group()
    assert await client.xpending(KEY, GROUP) == {
        "pending": 1,
        "min": entry,
        "max": entry,
        "consumers": [{"name": "first", "pending": 1}],
    }
    assert await second.read() == Delivery(unread, {"eventName": "unread"}, 1)

    await client.xgroup_destroy(KEY, GROUP)
    await client.xadd(KEY, {"eventName": "gap"})
    with pytest.raises(ResponseError, match="NOGROUP"):
        await second.read()
    await second.ensure_group()
    assert (await client.xpending(KEY, GROUP))["pending"] == 0
    assert await second.read() is None
    assert await client.xlen(KEY) == 4
    assert not await first.ack(delivery)
    new = await client.xadd(KEY, {"eventName": "new"})
    assert await second.read() == Delivery(new, {"eventName": "new"}, 1)


async def test_claim_skips_a_fresh_page_and_fences_heartbeat_and_ack(client: Redis) -> None:
    first, second = Stream(client, "first"), Stream(client, "second")
    await first.ensure_group()
    deliveries: list[Delivery] = []
    for number in range(13):
        await client.xadd(KEY, {"eventId": str(number)})
        delivery = await first.read()
        assert delivery is not None
        deliveries.append(delivery)

    # COUNT 1 scans up to ten entries. Leave a fresh prefix before the eligible tail.
    for delivery in deliveries[9:]:
        await client.xclaim(KEY, GROUP, "first", 0, [delivery.id], idle=120_000, justid=True)
    assert await first.heartbeat(deliveries[9])
    claimed = [delivery async for delivery in second.reclaim(60_000)]
    assert claimed == [Delivery(item.id, item.fields, 2) for item in deliveries[10:]]
    for old, new in zip(deliveries[10:], claimed, strict=True):
        assert not await first.heartbeat(old)
        assert not await first.ack(old)
        assert await second.heartbeat(new)
        pending = await client.xpending_range(KEY, GROUP, new.id, new.id, 1)
        assert (pending[0]["consumer"], pending[0]["times_delivered"]) == ("second", 2)
        assert await second.ack(new)
    assert not await first.close()
    assert await second.close()
    assert [row["name"] for row in await client.xinfo_consumers(KEY, GROUP)] == ["first"]
    assert (await client.xpending(KEY, GROUP))["pending"] == 10


async def test_same_name_after_two_transfers_cannot_use_old_receipt(client: Redis) -> None:
    first, second = Stream(client, "first"), Stream(client, "second")
    await first.ensure_group()
    await client.xadd(KEY, {"eventId": "a"})
    old = await first.read()
    assert old is not None
    [other] = [item async for item in second.reclaim(0)]
    [current] = [item async for item in first.reclaim(0)]
    assert (old.attempt, other.attempt, current.attempt) == (1, 2, 3)
    assert not await first.heartbeat(old)
    assert not await first.ack(old)
    assert await first.ack(current)
    assert not await first.ack(current)


async def test_owner_change_without_a_new_delivery_count(client: Redis) -> None:
    first, second = Stream(client, "first"), Stream(client, "second")
    await first.ensure_group()
    await client.xadd(KEY, {"eventId": "a"})
    item = await first.read()
    assert item is not None
    assert await client.xclaim(KEY, GROUP, "second", 0, [item.id], justid=True) == [item.id]
    pending = await client.xpending_range(KEY, GROUP, item.id, item.id, 1)
    assert (pending[0]["consumer"], pending[0]["times_delivered"]) == ("second", item.attempt)
    assert not await first.heartbeat(item)
    assert not await first.ack(item)
    assert await second.ack(item)
    assert (await client.xpending(KEY, GROUP))["pending"] == 0
