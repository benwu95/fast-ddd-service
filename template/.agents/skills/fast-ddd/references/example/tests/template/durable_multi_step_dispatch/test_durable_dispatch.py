import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID

import asyncpg
import pytest
from fast_ddd.context import User
from fast_ddd_adapter.tasks import PgQueuerTaskQueue
from fast_ddd_adapter.testing import unit_of_work_scope
from fast_ddd_port.tasks import RetryPolicy, TaskEnvelope, TaskRegistry, build_worker
from pgqueuer.types import QueueExecutionMode
from sqlalchemy import text
from sqlalchemy.pool import AsyncAdaptedQueuePool

from .conftest import ORGANIZATION, OTHER_ORGANIZATION, RECIPIENTS, Checkpoint, Database, State
from .dispatch import (
    TASK_NAME,
    DispatchPayload,
    LeaseLost,
    Send,
    Submission,
    dispatch,
    register_task,
    requeue,
    submit,
)

USER = User(id="dispatch-recipe")
QUEUE = PgQueuerTaskQueue()
AMOUNT = 7
COMMAND_KEY = "try-123"


class Interrupted(RuntimeError):
    pass


@dataclass(frozen=True)
class Request:
    step: str
    key: str
    payload: DispatchPayload


@dataclass
class Receiver:
    deduplicate: bool = True
    lose_reply: str | None = None
    requests: list[Request] = field(default_factory=list[Request])
    effects: list[Request] = field(default_factory=list[Request])

    async def send(self, step: str, key: str, payload: DispatchPayload) -> None:
        request = Request(step, key, payload)
        self.requests.append(request)
        if not self.deduplicate or all(effect.key != key for effect in self.effects):
            self.effects.append(request)
        if step == self.lose_reply:
            self.lose_reply = None
            raise Interrupted("receiver accepted the request but its response was lost")


def expected_request(result: Submission, step: str) -> Request:
    return Request(
        step,
        f"{result.id}:{step}",
        {
            "dispatchId": str(result.id),
            "organizationId": str(ORGANIZATION),
            "amount": AMOUNT,
            "recipients": ["recipient-a", "recipient-b"],
        },
    )


async def command(db: Database, amount: int = AMOUNT) -> Submission:
    with unit_of_work_scope(db.factory, user=USER, organization_id=ORGANIZATION):
        return await submit(QUEUE, COMMAND_KEY, amount)


async def retry_job(db: Database, result: Submission, organization: UUID = ORGANIZATION) -> bool:
    with unit_of_work_scope(db.factory, user=USER, organization_id=organization):
        return await requeue(QUEUE, result.id)


async def run_dispatch(
    db: Database, result: Submission, send: Send, organization: UUID = ORGANIZATION
) -> None:
    with unit_of_work_scope(db.factory, user=USER, organization_id=organization):
        await dispatch(db.factory, result.id, send)


async def drain(db: Database, send: Send) -> None:
    registry = TaskRegistry()
    register_task(registry, db.factory, send)
    connection = await asyncpg.connect(db.queue_dsn)
    try:
        worker = build_worker(connection, registry, db.factory, retry=RetryPolicy(max_retries=0))
        async with asyncio.timeout(15):
            await worker.run(mode=QueueExecutionMode.drain, dequeue_timeout=timedelta(seconds=1))
    finally:
        await connection.close()


async def test_rollback_removes_business_change_dispatch_and_job(database: Database) -> None:
    before = await database.state()
    assert before == State(0, RECIPIENTS, 0, (), ())

    async def abort() -> None:
        with unit_of_work_scope(
            database.factory, user=USER, organization_id=ORGANIZATION
        ) as provider:
            async with asyncio.timeout(10), provider:
                result = await submit(QUEUE, COMMAND_KEY, AMOUNT)
                counts = (
                    await provider.session.execute(
                        text("""
                        SELECT (SELECT count(*) FROM recipe_balance_writes),
                            (SELECT count(*) FROM recipe_dispatch),
                            (SELECT count(*) FROM pgqueuer)
                    """)
                    )
                ).one()
                assert tuple(counts) == (1, 1, 1)
                assert result.total == AMOUNT
                assert await database.state() == before
                raise Interrupted("before committing the outer transaction")

    with pytest.raises(Interrupted):
        await abort()
    assert await database.state() == before


async def test_committed_result_and_payload_are_visible_before_first_delivery(
    database: Database,
) -> None:
    result = await command(database)
    assert await command(database) == result
    with pytest.raises(ValueError, match="different amount"):
        await command(database, AMOUNT + 1)

    state = await database.state()
    expected = Checkpoint(result.id, AMOUNT, AMOUNT, RECIPIENTS, 0, None)
    assert (state.total, state.pending_recipients, state.writes, state.checkpoints) == (
        AMOUNT,
        (),
        1,
        (expected,),
    )
    (job,) = state.jobs
    assert job[:2] == (TASK_NAME, "queued")
    envelope = TaskEnvelope.model_validate_json(job[2])
    assert envelope.organization_id == ORGANIZATION
    assert envelope.data == {"dispatchId": str(result.id)}

    receiver = Receiver()
    pool = database.writer.pool
    assert isinstance(pool, AsyncAdaptedQueuePool)

    async def observe_send(step: str, key: str, payload: DispatchPayload) -> None:
        assert pool.checkedout() == 0
        current = await database.state()
        (checkpoint,) = current.checkpoints
        assert (checkpoint.id, checkpoint.result_total, checkpoint.recipients) == (
            result.id,
            result.total,
            RECIPIENTS,
        )
        assert checkpoint.next_step == len(receiver.requests)
        assert checkpoint.lease_token is not None
        assert current.writes == 1
        assert [job[:2] for job in current.jobs] == [(TASK_NAME, "picked")]
        await receiver.send(step, key, payload)

    await drain(database, observe_send)
    assert (
        receiver.requests
        == receiver.effects
        == [expected_request(result, "reserve"), expected_request(result, "notify")]
    )
    after = await database.state()
    assert after.checkpoints == (Checkpoint(result.id, AMOUNT, AMOUNT, RECIPIENTS, 2, None),)
    assert after.jobs == ()
    assert not await retry_job(database, result)


async def test_concurrent_replay_commits_business_once(database: Database) -> None:
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        with unit_of_work_scope(
            database.factory, user=USER, organization_id=ORGANIZATION
        ) as provider:
            async with provider:
                first = await submit(QUEUE, COMMAND_KEY, AMOUNT)
                pid = await provider.session.scalar(text("SELECT pg_backend_pid()"))
                assert isinstance(pid, int)
                second = group.create_task(command(database))
                await database.wait_for_blocked_writer(pid)
                assert (await database.state()).writes == 0
        assert await second == first

    state = await database.state()
    assert state.writes == 1
    assert state.total == AMOUNT
    assert len(state.checkpoints) == len(state.jobs) == 1


async def test_restart_between_steps_skips_confirmed_prefix(database: Database) -> None:
    result = await command(database)
    receiver = Receiver()

    async def stop_before_notify(step: str, key: str, payload: DispatchPayload) -> None:
        if step == "notify":
            raise Interrupted("after confirming reserve, before sending notify")
        await receiver.send(step, key, payload)

    await drain(database, stop_before_notify)
    assert receiver.requests == [expected_request(result, "reserve")]
    failed = await database.state()
    assert [job[:2] for job in failed.jobs] == [(TASK_NAME, "failed")]
    assert failed.checkpoints[0].next_step == 1
    assert not await retry_job(database, result)
    await database.expire(result.id)
    assert await command(database) == result
    assert await retry_job(database, result)
    await drain(database, receiver.send)
    assert (
        receiver.requests
        == receiver.effects
        == [expected_request(result, "reserve"), expected_request(result, "notify")]
    )
    done = await database.state()
    assert (done.writes, done.total, done.checkpoints[0].next_step) == (1, AMOUNT, 2)


@pytest.mark.parametrize("deduplicate", [True, False], ids=["deduplicating", "at-least-once"])
async def test_lost_reply_repeats_request_but_effect_depends_on_receiver(
    database: Database, deduplicate: bool
) -> None:
    result = await command(database)
    receiver = Receiver(deduplicate=deduplicate, lose_reply="notify")
    reserve = expected_request(result, "reserve")
    notify = expected_request(result, "notify")

    await drain(database, receiver.send)
    assert receiver.requests == receiver.effects == [reserve, notify]
    assert (await database.state()).checkpoints[0].next_step == 1
    assert await command(database) == result
    await database.expire(result.id)
    assert await retry_job(database, result)
    await drain(database, receiver.send)

    assert receiver.requests == [reserve, notify, notify]
    assert receiver.effects == ([reserve, notify] if deduplicate else [reserve, notify, notify])
    done = await database.state()
    assert (done.writes, done.total, done.checkpoints[0].next_step) == (1, AMOUNT, 2)


async def test_cancelled_worker_can_be_requeued_after_lease_expiry(database: Database) -> None:
    result = await command(database)
    paused = asyncio.Event()
    receiver = Receiver()

    async def pause(_step: str, _key: str, _payload: DispatchPayload) -> None:
        paused.set()
        await asyncio.Future[None]()

    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        cancelled = group.create_task(run_dispatch(database, result, pause))
        await paused.wait()
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
    assert (await database.state()).checkpoints[0].next_step == 0
    assert not await retry_job(database, result)
    await database.expire(result.id)
    assert await retry_job(database, result)
    assert len((await database.state()).jobs) == 2
    await drain(database, receiver.send)
    assert receiver.requests == [
        expected_request(result, "reserve"),
        expected_request(result, "notify"),
    ]
    assert (await database.state()).checkpoints[0].next_step == 2


@pytest.mark.parametrize("takeover", [False, True], ids=["expired", "replaced"])
async def test_late_confirmation_is_rejected(database: Database, takeover: bool) -> None:
    result = await command(database)
    old_ready = asyncio.Event()
    new_ready = asyncio.Event()
    finish_old = asyncio.Event()
    finish_new = asyncio.Event()
    receiver = Receiver()

    async def old_send(step: str, key: str, payload: DispatchPayload) -> None:
        old_ready.set()
        await finish_old.wait()
        await receiver.send(step, key, payload)

    async def new_send(step: str, key: str, payload: DispatchPayload) -> None:
        if step == "reserve":
            new_ready.set()
            await finish_new.wait()
        await receiver.send(step, key, payload)

    async def old_run() -> None:
        with pytest.raises(LeaseLost):
            await run_dispatch(database, result, old_send)

    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        old = group.create_task(old_run())
        await old_ready.wait()
        first_token = (await database.state()).checkpoints[0].lease_token
        assert first_token is not None
        await run_dispatch(database, result, receiver.send)
        assert receiver.requests == []
        await database.expire(result.id)
        expected_token = first_token
        if takeover:
            group.create_task(run_dispatch(database, result, new_send))
            await new_ready.wait()
            expected_token = (await database.state()).checkpoints[0].lease_token
            assert expected_token is not None
            assert expected_token != first_token
        finish_old.set()
        await old
        checkpoint = (await database.state()).checkpoints[0]
        assert checkpoint.next_step == 0
        assert checkpoint.lease_token == expected_token
        finish_new.set()

    assert receiver.requests[0] == expected_request(result, "reserve")
    if not takeover:
        await run_dispatch(database, result, receiver.send)
    assert receiver.requests == [
        expected_request(result, "reserve"),
        expected_request(result, "reserve"),
        expected_request(result, "notify"),
    ]
    assert receiver.effects == [
        expected_request(result, "reserve"),
        expected_request(result, "notify"),
    ]
    assert (await database.state()).checkpoints[0].next_step == 2


async def test_other_tenant_cannot_resume_dispatch(database: Database) -> None:
    result = await command(database)
    receiver = Receiver()
    assert not await retry_job(database, result, OTHER_ORGANIZATION)
    await run_dispatch(database, result, receiver.send, OTHER_ORGANIZATION)
    assert receiver.requests == []
    assert (await database.state()).checkpoints[0].next_step == 0
    assert (await database.state(OTHER_ORGANIZATION)).writes == 0
    assert len((await database.state()).jobs) == 1


async def test_dispatch_refuses_ambient_transaction_with_database_work(database: Database) -> None:
    result = await command(database)
    receiver = Receiver()
    with unit_of_work_scope(database.factory, user=USER, organization_id=ORGANIZATION) as provider:
        async with provider:
            await provider.session.scalar(text("SELECT 1"))
            with pytest.raises(RuntimeError, match="ambient transaction"):
                await dispatch(database.factory, result.id, receiver.send)
    assert receiver.requests == []
    assert (await database.state()).checkpoints[0].lease_token is None
