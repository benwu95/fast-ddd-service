import asyncio

import pytest

from .conftest import RedisCase
from .contract import NAMESPACE, Notification
from .sdk import ConnectionError
from .sender import LegacySender, managed_redis
from .wire import FOREIGN_ROOM, OTHER_ROOM, ROOM, connected, wait_until, wire_client, worker

_TRANSPORTS = ["polling", "websocket"]


@pytest.mark.parametrize("transport", _TRANSPORTS)
async def test_join_is_scoped_to_the_legacy_wire_and_tenant(
    redis_case: RedisCase, transport: str
) -> None:
    async with (
        worker(redis_case.url, redis_case.channel) as live,
        connected(live.url, transport) as member,
        connected(live.url, transport, "denied") as denied,
        connected(live.url, transport, "foreign") as foreign,
        wire_client() as unauthenticated,
    ):
        with pytest.raises(ConnectionError):
            await unauthenticated.connect(live.url, transport, token=None)
        assert not unauthenticated.client.connected
        assert await member.join(FOREIGN_ROOM) == {"joined": False}
        assert await member.join("") == {"joined": False}
        assert await member.join("999") == {"joined": False}
        assert await denied.join(ROOM) == {"joined": False}
        assert await foreign.join(ROOM) == {"joined": False}
        assert await foreign.join(FOREIGN_ROOM) == {"joined": True}
        assert await member.join(ROOM) == {"joined": True}
        sid = member.client.get_sid(NAMESPACE)
        assert sid is not None
        assert set(live.endpoint.server.rooms(sid, namespace=NAMESPACE)) == {sid, "41"}

        await live.endpoint.send(Notification(ROOM, "wire", "Ready"))
        assert await member.receipt() == {"updateId": "wire", "details": {"legacy_note": "Ready"}}
        await live.endpoint.send(Notification(FOREIGN_ROOM, "own-tenant", "Foreign"))
        assert await foreign.receipt() == {
            "updateId": "own-tenant",
            "details": {"legacy_note": "Foreign"},
        }
        await asyncio.gather(denied.no_receipt(), unauthenticated.no_receipt())

        await member.client.disconnect()
        await wait_until(lambda: live.endpoint.server.rooms(sid, namespace=NAMESPACE) == [])
        await live.endpoint.send(Notification(ROOM, "after-disconnect", "Ready"))
        await asyncio.gather(member.no_receipt(), foreign.no_receipt())


def _assert_publish_outcome(
    caplog: pytest.LogCaptureFixture, before: tuple[int, int], after: tuple[int, int], *, deny: bool
) -> None:
    calls, refusals = before
    logs = [
        record.getMessage()
        for record in caplog.records
        if "Cannot publish to redis" in record.getMessage()
    ]
    if deny:
        assert after == (calls, refusals + 2)
        assert logs == [
            "Cannot publish to redis... retrying",
            "Cannot publish to redis... giving up",
        ]
    else:
        assert after == (calls + 1, refusals)
        assert logs == []


@pytest.mark.parametrize("transport", _TRANSPORTS)
@pytest.mark.parametrize("remote", [False, True], ids=["same-worker", "cross-worker"])
@pytest.mark.parametrize("deny", [False, True], ids=["publish", "publish-denied"])
async def test_real_worker_delivery_and_producer_outcome(
    redis_case: RedisCase,
    caplog: pytest.LogCaptureFixture,
    transport: str,
    remote: bool,
    deny: bool,
) -> None:
    async with (
        worker(redis_case.producer_url, redis_case.channel) as producer,
        worker(redis_case.url, redis_case.channel) as peer,
    ):
        target_worker, other_worker = (peer, producer) if remote else (producer, peer)
        async with (
            connected(target_worker.url, transport) as target,
            connected(other_worker.url, transport) as control,
        ):
            assert await target.join(ROOM) == {"joined": True}
            assert await control.join(OTHER_ROOM) == {"joined": True}
            await redis_case.wait_for_subscribers(2)
            probe = Notification(ROOM, "ready", "probe")
            await other_worker.endpoint.send(probe)
            assert await target.receipt() == probe.payload()

            await redis_case.allow_publish(allowed=not deny)
            before = await redis_case.publish_counts()
            caplog.clear()
            update = Notification(ROOM, "from-producer", "Ready")
            assert await producer.endpoint.send(update) is None
            _assert_publish_outcome(caplog, before, await redis_case.publish_counts(), deny=deny)
            if not (deny and remote):
                assert await target.receipt() == update.payload()
            await asyncio.gather(target.no_receipt(), control.no_receipt())

            await redis_case.wait_for_subscribers(2)
            await redis_case.allow_publish(allowed=True)
            room, receiver = (OTHER_ROOM, control) if remote else (ROOM, target)
            recovery = Notification(room, "after-recovery", "Ready")
            await peer.endpoint.send(recovery)
            assert await receiver.receipt() == recovery.payload()


@pytest.mark.parametrize("deny", [False, True], ids=["publish", "publish-denied"])
async def test_write_only_sender_delivery(
    redis_case: RedisCase, caplog: pytest.LogCaptureFixture, deny: bool
) -> None:
    async with (
        worker(redis_case.url, redis_case.channel) as live,
        connected(live.url, "websocket") as target,
        managed_redis(redis_case.producer_url, redis_case.channel, write_only=True) as manager,
    ):
        assert await target.join(ROOM) == {"joined": True}
        await redis_case.wait_for_subscribers(1)
        send = LegacySender(manager)
        await redis_case.allow_publish(allowed=not deny)
        before = await redis_case.publish_counts()
        update = Notification(ROOM, "external", "Ready")
        assert await send(update) is None
        _assert_publish_outcome(caplog, before, await redis_case.publish_counts(), deny=deny)
        if not deny:
            assert await target.receipt() == update.payload()
        await target.no_receipt()
        assert manager.thread is None
        assert manager.pubsub is None
