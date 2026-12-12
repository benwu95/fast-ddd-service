import asyncio
from uuid import UUID

import pytest
from redis.asyncio import Redis

from .conftest import Database
from .controller import Event
from .stream import GROUP, KEY, Delivery, Stream
from .worker import Receipt, drain, handle

TENANT = UUID(int=1)
EVENT = UUID(int=42)


async def enqueue(
    client: Redis,
    name: str = "Credited",
    amount: int = 5,
    tenant: UUID = TENANT,
    event_id: UUID = EVENT,
) -> None:
    await client.xadd(
        KEY,
        {
            "eventName": name,
            "eventId": str(event_id),
            "organizationId": str(tenant),
            "amount": str(amount),
        },
    )


async def deliver(stream: Stream, name: str = "Credited", *, event_id: UUID = EVENT) -> Delivery:
    await enqueue(stream.client, name, event_id=event_id)
    item = await stream.read()
    assert item is not None
    return item


async def test_transfer_between_commit_and_ack(client: Redis, database: Database) -> None:
    old, new = Stream(client, "old"), Stream(client, "new")
    await old.ensure_group()
    item = await deliver(old)
    publishing = asyncio.Event()
    resume = asyncio.Event()
    calls: list[Event] = []

    async def publish(event: Event) -> None:
        calls.append(event)
        publishing.set()
        await resume.wait()

    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        task = group.create_task(handle(old, item, database.factory, publish))
        await publishing.wait()
        assert await database.rows() == [(TENANT, EVENT, 5)]
        assert (await client.xpending(KEY, GROUP))["consumers"] == [{"name": "old", "pending": 1}]
        [retry] = [d async for d in new.reclaim(0)]
        assert retry.id == item.id
        assert retry.attempt == 2
        assert not await old.heartbeat(item)
        resume.set()
        assert await task == Receipt("applied", False)
        assert (await client.xpending(KEY, GROUP))["consumers"] == [{"name": "new", "pending": 1}]
        assert await handle(new, retry, database.factory, publish) == Receipt("duplicate", True)
    assert (await client.xpending(KEY, GROUP))["pending"] == 0
    assert await database.rows() == [(TENANT, EVENT, 5)]
    assert calls == [Event(TENANT, EVENT, "Credited", 5)]


async def test_shared_group_rollback_exhaustion_and_next_event(
    client: Redis,
    database: Database,
) -> None:
    worker = Stream(client, "active")
    await worker.ensure_group()
    calls: list[Event] = []

    async def publish(event: Event) -> None:
        calls.append(event)

    await enqueue(client, amount=0, event_id=UUID(int=41))
    receipts: list[Receipt] = []
    await drain(worker, database.factory, publish, receipts.append, idle_ms=0)
    assert receipts == [Receipt("retry", False)]
    assert (await client.xpending(KEY, GROUP))["pending"] == 1
    assert await database.rows() == []
    assert not calls

    other = UUID(int=2)
    next_event = UUID(int=43)
    await enqueue(client)
    await enqueue(client)
    await enqueue(client, "Debited", 7, event_id=next_event)
    await enqueue(client, "Debited", 3, other)
    await drain(worker, database.factory, publish, receipts.append, idle_ms=0)
    assert receipts[1:] == [
        Receipt("exhausted", True),
        Receipt("applied", True),
        Receipt("duplicate", True),
        Receipt("applied", True),
        Receipt("applied", True),
    ]
    assert await database.rows() == [
        (TENANT, EVENT, 5),
        (TENANT, next_event, -7),
        (other, EVENT, -3),
    ]
    assert calls == [
        Event(TENANT, EVENT, "Credited", 5),
        Event(TENANT, next_event, "Debited", 7),
        Event(other, EVENT, "Debited", 3),
    ]
    assert (await client.xpending(KEY, GROUP))["pending"] == 0
    assert await client.xinfo_consumers(KEY, GROUP) == []


async def test_cancel_during_publish_leaves_work_for_takeover(
    client: Redis,
    database: Database,
) -> None:
    first, second = Stream(client, "stopping"), Stream(client, "replacement")
    await first.ensure_group()
    await enqueue(client)
    receipts: list[Receipt] = []
    started = asyncio.Event()
    attempts: list[Event] = []

    async def publish(event: Event) -> None:
        attempts.append(event)
        started.set()
        await asyncio.Event().wait()

    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        task = group.create_task(drain(first, database.factory, publish, receipts.append))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert receipts == []
        assert (await client.xpending(KEY, GROUP))["consumers"] == [
            {"name": "stopping", "pending": 1}
        ]
        assert await database.rows() == [(TENANT, EVENT, 5)]
        [retry] = [d async for d in second.reclaim(0)]
        assert await first.close()
        assert await handle(second, retry, database.factory, publish) == Receipt("duplicate", True)
    assert attempts == [Event(TENANT, EVENT, "Credited", 5)]
    assert await second.close()
    assert await client.xinfo_consumers(KEY, GROUP) == []


async def test_publisher_error_does_not_reverse_commit(client: Redis, database: Database) -> None:
    worker = Stream(client, "active")
    await worker.ensure_group()
    attempts: list[Event] = []

    async def unavailable(event: Event) -> None:
        attempts.append(event)
        raise TimeoutError

    item = await deliver(worker)
    assert await handle(worker, item, database.factory, unavailable) == Receipt("applied", True)
    assert attempts == [Event(TENANT, EVENT, "Credited", 5)]
    assert await database.rows() == [(TENANT, EVENT, 5)]
    assert (await client.xpending(KEY, GROUP))["pending"] == 0


async def test_unknown_event_and_over_budget_delivery(client: Redis, database: Database) -> None:
    worker = Stream(client, "active")
    await worker.ensure_group()
    calls: list[Event] = []

    async def publish(event: Event) -> None:
        calls.append(event)

    invalid = await deliver(worker, "Unknown", event_id=UUID(int=44))
    assert await handle(worker, invalid, database.factory, publish) == Receipt("retry", False)
    [retry] = [d async for d in worker.reclaim(0)]
    assert await handle(worker, retry, database.factory, publish) == Receipt("exhausted", True)
    original = await deliver(worker)
    [second] = [d async for d in worker.reclaim(0)]
    [third] = [d async for d in worker.reclaim(0)]
    assert third.attempt == 3
    assert original.id == second.id == third.id
    assert await handle(worker, original, database.factory, publish) == Receipt("stale", False)
    assert await handle(worker, third, database.factory, publish) == Receipt("exhausted", True)
    assert not calls
    assert await database.rows() == []
    assert (await client.xpending(KEY, GROUP))["pending"] == 0
