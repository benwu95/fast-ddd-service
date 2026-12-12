from functools import partial
from typing import Protocol, cast
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from redis.asyncio import Redis
from redis.exceptions import NoPermissionError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from testcontainers.core.container import DockerContainer

from .conftest import Database
from .controller import Event, receive
from .recovery import dispatch, handle_required
from .stream import GROUP, KEY, Delivery, Stream
from .test_worker import EVENT, TENANT, deliver, enqueue
from .worker import Receipt, handle

EXPECTED = Event(TENANT, EVENT, "Credited", 5)


async def transfer(old: Stream, new: Stream, item: Delivery) -> Delivery:
    async def owner() -> tuple[str, int]:
        [row] = await old.client.xpending_range(KEY, GROUP, item.id, item.id, 1)
        return row["consumer"], row["times_delivered"]

    assert await owner() == (old.owner, item.attempt)
    [retry] = [d async for d in new.reclaim(0)]
    assert retry.id == item.id
    assert await owner() == (new.owner, item.attempt + 1)
    assert not await old.ack(item)
    return retry


async def check_effects(client: Redis, database: Database, entries: int) -> None:
    assert (await client.xpending(KEY, GROUP))["pending"] == 0
    assert await database.rows() == [(TENANT, EVENT, 5)]
    assert await database.observer.scalar(text("SELECT dispatched FROM ledger")) is True
    postings = await client.xrange("postings")
    assert len(postings) == entries
    for index, (_, fields) in enumerate(postings):
        assert fields == {"organizationId": str(TENANT), "eventId": str(EVENT), "delta": "5"}
        assert await receive(database.factory, fields) is (index == 0)
    result = await database.observer.execute(
        text("SELECT organization_id, event_id, delta FROM received")
    )
    assert result.all() == [(TENANT, EVENT, 5)]


@pytest.mark.parametrize("failure", ["rollback", "lost_commit", "before_send", "accepted", "sent"])
async def test_recovery(
    client: Redis, database: Database, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    old, new = Stream(client, "old"), Stream(client, "new")
    await old.ensure_group()
    item = await deliver(old)
    analytics = AsyncMock()
    attempts: list[Event] = []
    commit = AsyncSession.commit

    async def interrupt(session: AsyncSession) -> None:
        assert await session.scalar(text("SELECT count(*) FROM ledger")) == 1
        if failure == "lost_commit":
            await commit(session)
        raise ConnectionError(failure)

    async def publish(event: Event) -> None:
        if failure == "before_send" and not attempts:
            raise ConnectionError(failure)
        attempts.append(event)
        await dispatch(client, event)
        if failure == "accepted":
            raise ConnectionError(failure)

    with monkeypatch.context() as patch:
        if failure in ("rollback", "lost_commit"):
            patch.setattr(AsyncSession, "commit", interrupt)
        if failure == "sent":
            patch.setattr(Stream, "ack", AsyncMock(side_effect=ConnectionError(failure)))
        with pytest.raises(ConnectionError, match=failure):
            await handle_required(old, item, database.factory, publish, analytics)

    assert analytics.await_count == int(failure not in ("rollback", "lost_commit"))
    assert len(attempts) == await client.xlen("postings") == int(failure in ("accepted", "sent"))
    if failure == "rollback":
        assert await database.rows() == []
    else:
        assert await database.rows() == [(TENANT, EVENT, 5)]
        assert await database.observer.scalar(text("SELECT dispatched FROM ledger")) is (
            failure == "sent"
        )

    retry = await transfer(old, new, item)

    async def resume(event: Event) -> None:
        attempts.append(event)
        await dispatch(client, event)

    result = await handle_required(new, retry, database.factory, resume, analytics)
    assert result == Receipt("applied" if failure == "rollback" else "duplicate", True)
    entries = 2 if failure == "accepted" else 1
    assert attempts == [EXPECTED] * entries
    assert analytics.await_count == int(failure != "lost_commit")
    await check_effects(client, database, entries)


class _Commands(Protocol):
    async def execute_command(self, *args: str) -> object: ...


async def test_refused_publish_recovers_beyond_budget(
    redis_server: DockerContainer,
    client: Redis,
    database: Database,
    caplog: pytest.LogCaptureFixture,
) -> None:
    a, b = Stream(client, "a"), Stream(client, "b")
    await a.ensure_group()
    first = await deliver(a)
    user, password = uuid4().hex, uuid4().hex
    admin = cast(_Commands, client)
    await admin.execute_command("ACL", "SETUSER", user, "on", f">{password}", "~postings")
    sqs = AsyncMock(side_effect=TimeoutError("SQS unavailable"))
    try:
        async with Redis(
            host=redis_server.get_container_host_ip(),
            port=int(redis_server.get_exposed_port(6379)),
            username=user,
            password=password,
            protocol=2,
        ) as producer:
            send = AsyncMock(wraps=partial(dispatch, producer))
            with pytest.raises(NoPermissionError):
                await handle_required(a, first, database.factory, send, sqs)
            second = await transfer(a, b, first)
            with pytest.raises(NoPermissionError):
                await handle_required(b, second, database.factory, send, sqs)
            assert await client.xlen("postings") == 0
            assert await database.rows() == [(TENANT, EVENT, 5)]
            assert await database.observer.scalar(text("SELECT dispatched FROM ledger")) is False
            third = await transfer(b, a, second)
            assert third.attempt == 3
            assert not await a.ack(first)
            await admin.execute_command("ACL", "SETUSER", user, "+xadd")
            result = await handle_required(a, third, database.factory, send, sqs)
            assert result == Receipt("duplicate", True)
            assert send.await_count == 3
    finally:
        await admin.execute_command("ACL", "DELUSER", user)
    sqs.assert_awaited_once_with(EXPECTED)
    assert "after-commit hook failed" in caplog.text
    assert "SQS unavailable" in caplog.text
    await check_effects(client, database, 1)


async def test_tenant_and_conflicting_replay(client: Redis, database: Database) -> None:
    worker = Stream(client, "active")
    await worker.ensure_group()
    send = partial(dispatch, client)
    sqs = AsyncMock()
    other = UUID(int=2)
    await enqueue(client)
    await enqueue(client, "Debited", 3, other)
    await enqueue(client, "Debited", 5)
    for _ in range(2):
        item = await worker.read()
        assert item is not None
        assert await handle_required(worker, item, database.factory, send, sqs) == Receipt(
            "applied", True
        )
    conflict = await worker.read()
    assert conflict is not None
    with pytest.raises(ValueError, match="conflict"):
        await handle_required(worker, conflict, database.factory, send, sqs)
    assert (await client.xpending(KEY, GROUP))["pending"] == 1
    assert sqs.await_count == 2
    rows = [(TENANT, EVENT, 5), (other, EVENT, -3)]
    assert await database.rows() == rows
    postings = await client.xrange("postings")
    assert len(postings) == 2
    for _, fields in postings:
        assert await receive(database.factory, fields)
    result = await database.observer.execute(
        text("SELECT organization_id, event_id, delta FROM received ORDER BY 1")
    )
    assert result.all() == rows


@pytest.mark.parametrize("legacy", [True, False])
async def test_missing_intent_never_authorizes_ack(
    client: Redis, database: Database, legacy: bool
) -> None:
    worker = Stream(client, "active")
    await worker.ensure_group()
    if legacy:
        item = await deliver(worker)
        assert await handle(worker, item, database.factory, AsyncMock()) == Receipt("applied", True)
    item = await deliver(worker)
    if not legacy:
        for _ in range(2):
            item = await transfer(worker, worker, item)
    send, sqs = AsyncMock(), AsyncMock()
    with pytest.raises(ValueError, match="missing"):
        await handle_required(worker, item, database.factory, send, sqs)
    assert (await client.xpending(KEY, GROUP))["pending"] == 1
    assert await database.rows() == ([(TENANT, EVENT, 5)] if legacy else [])
    send.assert_not_awaited()
    sqs.assert_not_awaited()


async def test_takeover_while_hook_runs(client: Redis, database: Database) -> None:
    old, new = Stream(client, "old"), Stream(client, "new")
    await old.ensure_group()
    item = await deliver(old)
    retries: list[Delivery] = []

    async def pause(_: Event) -> None:
        retries.append(await transfer(old, new, item))

    send = AsyncMock(wraps=partial(dispatch, client))
    assert await handle_required(old, item, database.factory, send, pause) == Receipt(
        "stale", False
    )
    [retry] = retries
    send.assert_not_awaited()
    assert await handle_required(old, item, database.factory, send, pause) == Receipt(
        "stale", False
    )
    assert await handle_required(new, retry, database.factory, send, pause) == Receipt(
        "duplicate", True
    )
    send.assert_awaited_once_with(EXPECTED)
    await check_effects(client, database, 1)


async def test_confirmation_is_scoped_to_one_pending_event(
    client: Redis, database: Database
) -> None:
    old, new = Stream(client, "old"), Stream(client, "new")
    await old.ensure_group()
    keys = [(TENANT, EVENT), (TENANT, UUID(int=43)), (UUID(int=2), EVENT)]
    sqs = AsyncMock()
    for tenant, event_id in keys:
        await enqueue(client, tenant=tenant, event_id=event_id)
        item = await old.read()
        assert item is not None
        with pytest.raises(TimeoutError):
            await handle_required(
                old, item, database.factory, AsyncMock(side_effect=TimeoutError), sqs
            )

    async def flags() -> list[tuple[UUID, UUID, bool]]:
        result = await database.observer.execute(
            text("SELECT organization_id, event_id, dispatched FROM ledger ORDER BY 1, 2")
        )
        return [cast(tuple[UUID, UUID, bool], tuple(row)) for row in result]

    assert await flags() == [(tenant, event, False) for tenant, event in keys]
    retries = [d async for d in new.reclaim(0)]
    assert len(retries) == len(keys)
    for index, retry in enumerate(retries):
        receipt = await handle_required(
            new, retry, database.factory, partial(dispatch, client), sqs
        )
        assert receipt == Receipt("duplicate", True)
        assert await flags() == [
            (tenant, event, position <= index) for position, (tenant, event) in enumerate(keys)
        ]
    assert sqs.await_count == len(keys)
    assert (await client.xpending(KEY, GROUP))["pending"] == 0
    postings = await client.xrange("postings")
    assert len(postings) == len(keys)
    for _, fields in postings:
        assert await receive(database.factory, fields)
    result = await database.observer.execute(
        text("SELECT organization_id, event_id, delta FROM received ORDER BY 1, 2")
    )
    assert result.all() == await database.rows() == [(tenant, event, 5) for tenant, event in keys]
