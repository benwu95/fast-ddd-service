from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import current_session_provider
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Kind = Literal["Credited", "Debited"]
type Publish = Callable[[Event], Awaitable[None]]


@dataclass(frozen=True)
class Event:
    organization_id: UUID
    event_id: UUID
    name: Kind
    amount: int

    @property
    def delta(self) -> int:
        return self.amount if self.name == "Credited" else -self.amount

    @property
    def key(self) -> dict[str, UUID]:
        return {"tenant": self.organization_id, "event": self.event_id}


async def _apply(event: Event, required: bool) -> bool:
    result = await current_session_provider().session.scalar(
        text("""
            INSERT INTO ledger (organization_id, event_id, delta, dispatched)
            VALUES (:tenant, :event, :delta, :sent)
            ON CONFLICT (organization_id, event_id) DO NOTHING
            RETURNING event_id
        """),
        {**event.key, "delta": event.delta, "sent": False if required else None},
    )
    return result is not None


async def record(event: Event, publish: Publish, *, required: bool = False) -> bool:
    provider = current_session_provider()
    if provider.is_active:
        raise RuntimeError("stream delivery must own the outermost transaction")

    async def operation() -> bool:
        if not await _apply(event, required):
            return False
        provider.after_commit(lambda: publish(event))
        return True

    return await execute(operation)


async def sent(factory: async_sessionmaker[AsyncSession], event: Event) -> bool:
    async with factory() as session:
        row = (
            await session.execute(
                text("""
                SELECT delta, dispatched FROM ledger
                WHERE organization_id = :tenant AND event_id = :event
            """),
                event.key,
            )
        ).one_or_none()
    if row is None or row.dispatched is None:
        raise ValueError("missing dispatch intent")
    if row.delta != event.delta:
        raise ValueError("conflicting event payload")
    return bool(row.dispatched)


async def confirm(factory: async_sessionmaker[AsyncSession], event: Event) -> None:
    async with factory.begin() as session:
        confirmed = await session.scalar(
            text("""
                UPDATE ledger SET dispatched = true
                WHERE organization_id = :tenant AND event_id = :event
                  AND delta = :delta AND dispatched IS NOT NULL
                RETURNING event_id
            """),
            {**event.key, "delta": event.delta},
        )
        if confirmed is None:
            raise ValueError("missing matching dispatch intent")


async def receive(factory: async_sessionmaker[AsyncSession], fields: dict[str, str]) -> bool:
    async with factory.begin() as session:
        applied = await session.scalar(
            text("""
                INSERT INTO received (organization_id, event_id, delta)
                VALUES (:tenant, :event, :delta)
                ON CONFLICT (organization_id, event_id) DO NOTHING
                RETURNING event_id
            """),
            {
                "tenant": UUID(fields["organizationId"]),
                "event": UUID(fields["eventId"]),
                "delta": int(fields["delta"]),
            },
        )
        return applied is not None
