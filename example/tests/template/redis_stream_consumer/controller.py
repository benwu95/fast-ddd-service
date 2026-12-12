from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import current_session_provider
from sqlalchemy import text

type Kind = Literal["Credited", "Debited"]
type Publish = Callable[[Event], Awaitable[None]]


@dataclass(frozen=True)
class Event:
    organization_id: UUID
    event_id: UUID
    name: Kind
    amount: int


async def _apply(event: Event) -> bool:
    delta = event.amount if event.name == "Credited" else -event.amount
    result = await current_session_provider().session.scalar(
        text("""
            INSERT INTO ledger (organization_id, event_id, delta)
            VALUES (:tenant, :event, :delta)
            ON CONFLICT (organization_id, event_id) DO NOTHING
            RETURNING event_id
        """),
        {"tenant": event.organization_id, "event": event.event_id, "delta": delta},
    )
    return result is not None


async def record(event: Event, publish: Publish) -> bool:
    provider = current_session_provider()
    if provider.is_active:
        raise RuntimeError("stream delivery must own the outermost transaction")

    async def operation() -> bool:
        if not await _apply(event):
            return False
        provider.after_commit(lambda: publish(event))
        return True

    return await execute(operation)
