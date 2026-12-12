import asyncio
from typing import ClassVar
from uuid import uuid4

import pytest
from fast_ddd.errors import DomainError, ErrorKind
from fast_ddd.serialization import JsonValue
from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import SessionProvider, session_provider_scope
from sqlalchemy.ext.asyncio import async_sessionmaker

from .command import stage_update
from .conftest import Database, RedisCase
from .contract import Identity, Notification, Sender
from .endpoint import Update
from .sender import LegacySender
from .wire import OWNERS, ROOM, connected, worker


class _RolledBack(DomainError):
    code: ClassVar[str] = "legacy_socketio.rolled_back"
    kind: ClassVar[ErrorKind] = ErrorKind.CONFLICT
    message: ClassVar[str] = "The update was rolled back."


class _StalledTransport:
    async def emit(self, event: str, data: JsonValue, *, namespace: str, room: str) -> None:
        assert (event, namespace, room) == ("recordChanged", "/legacy", ROOM)
        assert data is not None
        await asyncio.Event().wait()


def transaction(
    database: Database,
    outcome: str,
    observer_at_send: list[tuple[str | None, bool]],
    *,
    pause: tuple[asyncio.Event, asyncio.Event] | None = None,
) -> Update:
    sessions = async_sessionmaker(database.writer)
    stalled = LegacySender(_StalledTransport(), timeout=0.05)

    async def update(identity: Identity, notification: Notification, send: Sender) -> None:
        provider = SessionProvider(sessions)

        async def after_commit(value: Notification) -> None:
            observer_at_send.append((await database.read(value.update_id), provider.is_active))
            await (stalled if outcome == "timeout" else send)(value)

        async def operation() -> None:
            await stage_update(identity, notification, owners=OWNERS.get, send=after_commit)
            if pause is not None:
                staged, finish = pause
                staged.set()
                await finish.wait()
            if outcome == "rollback":
                raise _RolledBack()

        with session_provider_scope(provider):
            await execute(operation)

    return update


@pytest.mark.parametrize("outcome", ["commit", "rollback", "timeout"])
async def test_http_transaction_controls_legacy_delivery(
    redis_case: RedisCase, database: Database, caplog: pytest.LogCaptureFixture, outcome: str
) -> None:
    staged = asyncio.Event()
    finish = asyncio.Event()
    observer_at_send: list[tuple[str | None, bool]] = []
    update = transaction(database, outcome, observer_at_send, pause=(staged, finish))
    update_id = uuid4().hex
    body = {"updateId": update_id, "note": "Ready"}
    async with (
        worker(redis_case.url, redis_case.channel, update=update) as live,
        connected(live.url, "polling") as client,
    ):
        assert await client.join(ROOM) == {"joined": True}
        endpoint = f"{live.url}/records/{ROOM}"
        async with client.http.post(endpoint, json=body) as response:
            assert response.status == 401
        async with client.http.post(
            endpoint, json=body, headers={"Authorization": "Bearer foreign"}
        ) as response:
            assert response.status == 403
        assert not staged.is_set()

        async def post() -> int:
            async with client.http.post(
                endpoint, json=body, headers={"Authorization": "Bearer member"}
            ) as response:
                return response.status

        before = await redis_case.publish_counts()
        async with asyncio.TaskGroup() as tasks:
            request = tasks.create_task(post())
            try:
                async with asyncio.timeout(4):
                    await staged.wait()
                assert await database.read(update_id) is None
                assert observer_at_send == []
                assert await redis_case.publish_counts() == before
                await client.no_receipt()
            finally:
                finish.set()

        if outcome == "rollback":
            assert request.result() == 409
            assert await database.read(update_id) is None
            assert observer_at_send == []
            assert await redis_case.publish_counts() == before
        else:
            assert request.result() == 204
            assert await database.read(update_id) == "Ready"
            assert observer_at_send == [("Ready", False)]
            if outcome == "commit":
                assert await client.receipt() == {
                    "updateId": update_id,
                    "details": {"legacy_note": "Ready"},
                }
            else:
                assert any(
                    record.exc_info is not None
                    and record.exc_info[0] is TimeoutError
                    and record.name == "fast_ddd_adapter.session"
                    for record in caplog.records
                )
                assert await redis_case.publish_counts() == before
        await client.no_receipt()
