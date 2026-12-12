from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TypedDict, cast
from uuid import UUID, uuid4

from fast_ddd.context import current_organization_id
from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import current_session_provider
from fast_ddd_adapter.task_queue import TaskQueue
from fast_ddd_port.models import MessageModel
from fast_ddd_port.tasks import TaskEnvelope, TaskRegistry
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

TASK_NAME = "dispatch.deliver"
STEPS = ("reserve", "notify")
LEASE_DURATION = timedelta(seconds=30)


class DispatchPayload(TypedDict):
    dispatchId: str
    organizationId: str
    amount: int
    recipients: list[str]


type Send = Callable[[str, str, DispatchPayload], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Submission:
    id: UUID
    total: int


@dataclass(frozen=True, slots=True)
class _Lease:
    token: UUID
    step: int
    amount: int
    recipients: tuple[str, ...]


class LeaseLost(RuntimeError):
    pass


def _organization() -> UUID:
    organization_id = current_organization_id()
    if organization_id is None:
        raise ValueError("dispatch requires an organization")
    return organization_id


async def _enqueue(queue: TaskQueue, organization_id: UUID, dispatch_id: UUID) -> bool:
    return await queue.enqueue(
        TASK_NAME, {"dispatchId": str(dispatch_id)}, organization_id=organization_id
    )


async def submit(queue: TaskQueue, command_key: str, amount: int) -> Submission:
    organization_id = _organization()

    async def operation() -> Submission:
        session = current_session_provider().session
        scope = {"organization_id": organization_id, "command_key": command_key}
        balance = (
            await session.execute(
                text("""
                    SELECT total, pending_recipients FROM recipe_balance
                    WHERE organization_id = :organization_id FOR UPDATE
                """),
                scope,
            )
        ).one()
        previous = (
            await session.execute(
                text("""
                    SELECT id, amount, result_total FROM recipe_dispatch
                    WHERE organization_id = :organization_id AND command_key = :command_key
                """),
                scope,
            )
        ).one_or_none()
        if previous is not None:
            if previous[1] != amount:
                raise ValueError("command key already used with a different amount")
            return Submission(cast(UUID, previous[0]), cast(int, previous[2]))

        recipients = cast(list[str], balance[1])
        if not recipients:
            raise ValueError("no pending recipients for this organization")

        result = Submission(uuid4(), cast(int, balance[0]) + amount)
        await session.execute(
            text("""
                UPDATE recipe_balance SET total = :total, pending_recipients = ARRAY[]::text[]
                WHERE organization_id = :organization_id
            """),
            {"total": result.total, "organization_id": organization_id},
        )
        await session.execute(
            text("""
                INSERT INTO recipe_dispatch
                    (id, organization_id, command_key, amount, result_total, recipients)
                VALUES (:id, :organization_id, :command_key, :amount, :total, :recipients)
            """),
            {
                **scope,
                "id": result.id,
                "amount": amount,
                "total": result.total,
                "recipients": recipients,
            },
        )
        await _enqueue(queue, organization_id, result.id)
        return result

    return await execute(operation)


async def _lock_dispatch(session: AsyncSession, organization_id: UUID, dispatch_id: UUID) -> bool:
    locked = await session.scalar(
        text("""
            SELECT id FROM recipe_dispatch
            WHERE id = :id AND organization_id = :organization_id FOR UPDATE
        """),
        {"id": dispatch_id, "organization_id": organization_id},
    )
    return locked is not None


async def _claim(
    factory: async_sessionmaker[AsyncSession], organization_id: UUID, dispatch_id: UUID
) -> _Lease | None:
    async with factory.begin() as session:
        if not await _lock_dispatch(session, organization_id, dispatch_id):
            return None
        token = uuid4()
        row = (
            await session.execute(
                text("""
                    UPDATE recipe_dispatch
                    SET lease_token = :token, lease_until = clock_timestamp() + :duration
                    WHERE id = :id AND organization_id = :organization_id
                        AND next_step < :step_count
                        AND (lease_until IS NULL OR lease_until <= clock_timestamp())
                    RETURNING next_step, amount, recipients
                """),
                {
                    "id": dispatch_id,
                    "organization_id": organization_id,
                    "token": token,
                    "duration": LEASE_DURATION,
                    "step_count": len(STEPS),
                },
            )
        ).one_or_none()
        if row is None:
            return None
        return _Lease(token, cast(int, row[0]), cast(int, row[1]), tuple(cast(list[str], row[2])))


async def _confirm(
    factory: async_sessionmaker[AsyncSession],
    organization_id: UUID,
    dispatch_id: UUID,
    lease: _Lease,
) -> None:
    async with factory.begin() as session:
        if not await _lock_dispatch(session, organization_id, dispatch_id):
            raise LeaseLost(f"dispatch {dispatch_id} no longer exists")
        confirmed = await session.scalar(
            text("""
                UPDATE recipe_dispatch
                SET next_step = next_step + 1, lease_token = NULL, lease_until = NULL
                WHERE id = :id AND organization_id = :organization_id
                    AND next_step = :expected_step AND lease_token = :token
                    AND lease_until > clock_timestamp()
                RETURNING next_step
            """),
            {
                "id": dispatch_id,
                "organization_id": organization_id,
                "expected_step": lease.step,
                "token": lease.token,
            },
        )
        if confirmed is None:
            raise LeaseLost(f"dispatch {dispatch_id} lost its lease")


async def dispatch(
    factory: async_sessionmaker[AsyncSession], dispatch_id: UUID, send: Send
) -> None:
    provider = current_session_provider()
    if provider.is_active and provider.session.in_transaction():
        raise RuntimeError("dispatch cannot run inside an ambient transaction")

    organization_id = _organization()
    while (lease := await _claim(factory, organization_id, dispatch_id)) is not None:
        step = STEPS[lease.step]
        await send(
            step,
            f"{dispatch_id}:{step}",
            {
                "dispatchId": str(dispatch_id),
                "organizationId": str(organization_id),
                "amount": lease.amount,
                "recipients": list(lease.recipients),
            },
        )
        await _confirm(factory, organization_id, dispatch_id, lease)


async def requeue(queue: TaskQueue, dispatch_id: UUID) -> bool:
    organization_id = _organization()

    async def operation() -> bool:
        available = await current_session_provider().session.scalar(
            text("""
                SELECT id FROM recipe_dispatch
                WHERE id = :id AND organization_id = :organization_id
                    AND next_step < :step_count
                    AND (lease_until IS NULL OR lease_until <= clock_timestamp())
            """),
            {"id": dispatch_id, "organization_id": organization_id, "step_count": len(STEPS)},
        )
        return available is not None and await _enqueue(queue, organization_id, dispatch_id)

    return await execute(operation)


class _DispatchData(MessageModel):
    dispatch_id: UUID


def register_task(
    registry: TaskRegistry, factory: async_sessionmaker[AsyncSession], send: Send
) -> None:
    async def handle(_: TaskEnvelope, data: _DispatchData) -> None:
        await dispatch(factory, data.dispatch_id, send)

    registry.task(TASK_NAME, _DispatchData, handle)
