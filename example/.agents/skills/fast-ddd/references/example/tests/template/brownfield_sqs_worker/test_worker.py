import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import UUID

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine

from . import worker
from .conftest import ORG, OTHER, Database, Rows
from .worker import Delivery

PRIMARY = "https://sqs.us-east-1.amazonaws.com/123456789012/jobs"
DLQ = f"{PRIMARY}-dead"
ARN = "arn:aws:sqs:us-east-1:123456789012:jobs"
DEAD = f"{ARN}-dead"
ENV = {
    "SQS_PRIMARY_URL": PRIMARY,
    "SQS_DLQ_URL": DLQ,
    "SQS_PRIMARY_ARN": ARN,
    "SQS_DLQ_ARN": DEAD,
    "SQS_MAX_RECEIVE_COUNT": "4",
}
PENDING: Rows = [("pending", None, 0)] * 3


def delivery(receipt: str, job: int = 1, resource: int = 1, org: UUID = ORG) -> Delivery:
    return Delivery(
        receipt, json.dumps({"organizationId": str(org), "resourceId": resource, "jobId": job})
    )


class Queue:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.stop = asyncio.Event()
        self.messages = asyncio.Queue[Delivery | None]()
        self.polls = asyncio.Queue[tuple[str, int, int]]()
        self.renewing = asyncio.Queue[None]()
        self.release = asyncio.Event()
        self.release.set()
        self.fail_delete = False
        self.extend_error: BaseException | None = None
        self.events: list[str] = []
        self.deletes: list[tuple[str, str, Rows]] = []
        self.extensions: list[tuple[str, str, int]] = []
        self.attrs = {
            PRIMARY: {
                "QueueArn": ARN,
                "RedrivePolicy": json.dumps({"deadLetterTargetArn": DEAD, "maxReceiveCount": "4"}),
            },
            DLQ: {"QueueArn": DEAD},
        }

    @asynccontextmanager
    async def connect(self) -> AsyncGenerator["Queue"]:
        self.events.append("open")
        try:
            yield self
        finally:
            self.events.append("close")

    async def attributes(self, url: str) -> dict[str, str]:
        return self.attrs[url]

    async def receive(self, url: str, wait: int, visibility: int) -> Delivery | None:
        self.polls.put_nowait((url, wait, visibility))
        return await self.messages.get()

    async def extend(self, url: str, receipt: str, visibility: int) -> None:
        self.extensions.append((url, receipt, visibility))
        self.renewing.put_nowait(None)
        await self.release.wait()
        self.events.append("renewed")
        if self.extend_error is not None:
            raise self.extend_error

    async def delete(self, url: str, receipt: str) -> None:
        self.deletes.append((url, receipt, await self.db.rows()))
        self.events.append("delete")
        if self.fail_delete:
            raise OSError

    async def run(self, *args: str, env: dict[str, str] = ENV) -> None:
        await worker.main(
            list(args), environ=env, dsn=self.db.dsn, connect=self.connect, stop=self.stop
        )

    def finish(self) -> None:
        self.stop.set()
        self.messages.put_nowait(None)


@pytest.fixture(autouse=True)
def fast_heartbeat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.03)


@pytest.mark.parametrize(
    ("args", "environment", "url"),
    [
        ((), ENV, PRIMARY),
        ((), {**ENV, "SQS_ROLE": "dlq"}, DLQ),
        (
            ("--role", "primary", "--primary-url", PRIMARY),
            {**ENV, "SQS_ROLE": "dlq", "SQS_PRIMARY_URL": ""},
            PRIMARY,
        ),
        (
            ("--role", "dlq", "--dlq-url", DLQ, "--max-receive-count", "4"),
            {**ENV, "SQS_DLQ_URL": "wrong", "SQS_MAX_RECEIVE_COUNT": "7"},
            DLQ,
        ),
    ],
)
async def test_cli(
    db: Database, args: tuple[str, ...], environment: dict[str, str], url: str
) -> None:
    queue = Queue(db)
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        tasks.create_task(queue.run(*args, env=environment))
        assert await queue.polls.get() == (url, 10, 30)
        queue.messages.put_nowait(None)
        assert await queue.polls.get() == (url, 10, 30)
        queue.finish()


@pytest.mark.parametrize("key", [*ENV, "SQS_ROLE"])
async def test_empty_is_not_missing(db: Database, key: str) -> None:
    queue = Queue(db)
    option = "--" + key.removeprefix("SQS_").lower().replace("_", "-")
    with pytest.raises(ValueError, match=key):
        await queue.run(option, "")
    with pytest.raises(ValueError, match=key):
        await queue.run(env={**ENV, key: ""})
    assert not queue.events


@pytest.mark.parametrize("role", ["primary", "dlq"])
@pytest.mark.parametrize(
    ("queue_url", "key", "value"),
    [
        (PRIMARY, "QueueArn", DEAD),
        (DLQ, "QueueArn", ARN),
        (PRIMARY, "RedrivePolicy", "{}"),
        (PRIMARY, "RedrivePolicy", json.dumps({"deadLetterTargetArn": ARN, "maxReceiveCount": 4})),
        (PRIMARY, "RedrivePolicy", json.dumps({"deadLetterTargetArn": DEAD, "maxReceiveCount": 5})),
    ],
)
async def test_check_before_poll(
    db: Database, role: str, queue_url: str, key: str, value: str
) -> None:
    queue = Queue(db)
    queue.attrs[queue_url][key] = value
    with pytest.raises(ValueError, match=r"queue identity|_Policy"):
        await queue.run("--role", role)
    assert queue.polls.empty()
    assert queue.events == ["open", "close"]


@pytest.mark.parametrize(
    ("role", "url", "status"), [("primary", PRIMARY, "done"), ("dlq", DLQ, "failed")]
)
async def test_redelivery(db: Database, role: str, url: str, status: str) -> None:
    queue = Queue(db)
    result: Rows = [(status, 3, 1)] * 3
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        tasks.create_task(queue.run("--role", role))
        await queue.polls.get()
        queue.messages.put_nowait(delivery("commit-fault", job=3))
        await queue.polls.get()
        assert not queue.deletes
        assert await db.rows() == PENDING
        await db.allow(3)
        queue.fail_delete = True
        queue.messages.put_nowait(delivery("delete-fault", job=3))
        await queue.polls.get()
        assert queue.deletes == [(url, "delete-fault", result)]
        queue.fail_delete = False
        queue.messages.put_nowait(delivery("retry", job=3))
        await queue.polls.get()
        assert queue.deletes == [(url, "delete-fault", result), (url, "retry", result)]
        queue.finish()
    assert await db.rows() == result
    assert await db.rows(OTHER) == await db.rows(resource=2) == PENDING


@pytest.mark.parametrize("rival", [1, 2])
async def test_concurrent_roles(db: Database, rival: int) -> None:
    first, second = Queue(db), Queue(db)
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        async with db.observer.begin() as blocker:
            await blocker.execute(text("SELECT * FROM work_item WHERE part = 0 FOR UPDATE"))
            tasks.create_task(first.run("--role", "primary"))
            tasks.create_task(second.run("--role", "dlq"))
            assert await first.polls.get() == (PRIMARY, 10, 30)
            assert await second.polls.get() == (DLQ, 10, 30)
            first.messages.put_nowait(delivery("one"))
            second.messages.put_nowait(delivery("two", job=rival))
            await db.wait_for_locks(2)
            async with asyncio.timeout(3):
                for _ in range(2):
                    await first.renewing.get()
                    await second.renewing.get()
            assert not first.deletes
            assert not second.deletes
        await first.polls.get()
        await second.polls.get()
        first.finish()
        second.finish()
    rows = await db.rows()
    assert rows in ([("done", 1, 1)] * 3, [("failed", rival, 1)] * 3)
    for queue, url, receipt in ((first, PRIMARY, "one"), (second, DLQ, "two")):
        assert set(queue.extensions) == {(url, receipt, 30)}
        assert queue.deletes == [(url, receipt, rows)]


@pytest.mark.parametrize("phase", ["poll", "lock", "renewal-fault", "renewal-cancelled"])
async def test_shutdown(db: Database, monkeypatch: pytest.MonkeyPatch, phase: str) -> None:
    queue = Queue(db)
    queue.release.clear()
    if phase == "renewal-fault":
        queue.extend_error = OSError()
    elif phase == "renewal-cancelled":
        queue.extend_error = asyncio.CancelledError()
    returned = asyncio.Event()
    create = worker.create_async_engine

    def disposed(*_: object) -> None:
        queue.events.append("dispose")

    def observe(dsn: str, **kwargs: object) -> AsyncEngine:
        engine = create(dsn, **kwargs)
        event.listen(engine.sync_engine, "engine_disposed", disposed)
        event.listen(engine.sync_engine, "checkin", lambda *_: returned.set())
        return engine

    monkeypatch.setattr(worker, "create_async_engine", observe)
    before = asyncio.all_tasks()
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        async with db.observer.begin() as blocker:
            await blocker.execute(text("SELECT * FROM work_item WHERE part = 0 FOR UPDATE"))
            tasks.create_task(queue.run())
            await queue.polls.get()
            if phase != "poll":
                queue.messages.put_nowait(delivery("active"))
                await db.wait_for_locks(1)
                await queue.renewing.get()
            queue.stop.set()
            queue.stop.set()
            queue.messages.put_nowait(delivery("late", resource=2))
        if phase != "poll":
            await returned.wait()
            assert await db.rows() == [("done", 1, 1)] * 3
            assert queue.events == ["open"]
            queue.release.set()
    assert queue.polls.empty()
    assert await db.rows(resource=2) == PENDING
    assert not asyncio.all_tasks() - before
    if phase == "poll":
        assert queue.events == ["open", "close", "dispose"]
        assert await db.rows() == PENDING
    else:
        assert await db.rows() == [("done", 1, 1)] * 3
        assert queue.extensions == [(PRIMARY, "active", 30)]
        deleted = [] if phase.startswith("renewal-") else ["delete"]
        assert queue.events == ["open", "renewed", *deleted, "close", "dispose"]


async def test_invalid_or_unknown_work_stays_unconfirmed(db: Database) -> None:
    queue = Queue(db)
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        tasks.create_task(queue.run())
        await queue.polls.get()
        for message in (Delivery("broken", "{}"), delivery("unknown", org=UUID(int=3))):
            queue.messages.put_nowait(message)
            await queue.polls.get()
        queue.finish()
    assert not queue.deletes
    assert await db.rows() == PENDING


@pytest.mark.parametrize("error", [OSError, asyncio.CancelledError])
async def test_renewal_failure_during_lock_aborts_without_confirmation(
    db: Database, error: type[BaseException]
) -> None:
    queue = Queue(db)
    queue.extend_error = error()
    queue.release.clear()
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks:
        tasks.create_task(queue.run())
        await queue.polls.get()
        async with db.observer.begin() as blocker:
            await blocker.execute(text("SELECT * FROM work_item WHERE part = 0 FOR UPDATE"))
            queue.messages.put_nowait(delivery("lost"))
            await db.wait_for_locks(1)
            await queue.renewing.get()
            queue.release.set()
            # A lock timeout would otherwise look like a heartbeat-induced rollback.
            async with asyncio.timeout(3):
                await queue.polls.get()
            assert not queue.deletes
            assert await db.rows() == PENDING
        queue.extend_error = None
        queue.messages.put_nowait(delivery("replay"))
        await queue.polls.get()
        queue.finish()
    assert queue.deletes == [(PRIMARY, "replay", [("done", 1, 1)] * 3)]


async def test_worker_cancellation_propagates_and_joins_heartbeat(db: Database) -> None:
    queue = Queue(db)
    queue.release.clear()
    async with asyncio.timeout(12), asyncio.TaskGroup() as tasks, db.observer.begin() as blocker:
        await blocker.execute(text("SELECT * FROM work_item WHERE part = 0 FOR UPDATE"))
        consumer = tasks.create_task(queue.run())
        queue.messages.put_nowait(delivery("cancel"))
        await db.wait_for_locks(1)
        await queue.renewing.get()
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer
    assert not queue.deletes
    assert queue.events == ["open", "close"]
    assert await db.rows() == PENDING
