import logging
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from fast_ddd.context import User, unit_of_work_context
from fast_ddd_adapter.session import SessionProvider, session_provider_scope
from fast_ddd_port.models import MessageModel
from pydantic import Field, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .controller import Event, Kind, Publish, record
from .stream import GROUP, Delivery, Stream

MAX_DELIVERIES = 2
logger = logging.getLogger(__name__)


class Message(MessageModel):
    organization_id: UUID
    event_id: UUID
    event_name: Kind
    amount: int = Field(ge=0, le=2_147_483_647)

    def event(self) -> Event:
        return Event(self.organization_id, self.event_id, self.event_name, self.amount)


@dataclass(frozen=True)
class Receipt:
    outcome: str
    acked: bool


async def apply_event(
    event: Event,
    factory: async_sessionmaker[AsyncSession],
    publish: Publish,
    *,
    required: bool = False,
) -> bool:
    with (
        unit_of_work_context(
            user=User(id=f"consumer:{GROUP}"),
            organization_id=event.organization_id,
            parent_event_id=event.event_id,
        ),
        session_provider_scope(SessionProvider(factory)),
    ):
        return await record(event, publish, required=required)


async def handle(
    stream: Stream, item: Delivery, factory: async_sessionmaker[AsyncSession], publish: Publish
) -> Receipt:
    if not await stream.heartbeat(item):
        return Receipt("stale", False)

    outcome = "exhausted"
    if item.attempt <= MAX_DELIVERIES:
        try:
            event = Message.model_validate(item.fields).event()
            applied = await apply_event(event, factory, publish)
            outcome = "applied" if applied else "duplicate"
        except (ValidationError, IntegrityError):
            if item.attempt < MAX_DELIVERIES:
                return Receipt("retry", False)

    if outcome == "exhausted":
        logger.warning("delivery exhausted: %s %s %s", stream.owner, item.id, item.attempt)
    return Receipt(outcome, await stream.ack(item))


async def drain(
    stream: Stream,
    factory: async_sessionmaker[AsyncSession],
    publish: Publish,
    observe: Callable[[Receipt], None],
    *,
    idle_ms: int = 60_000,
) -> None:
    try:
        async for item in stream.reclaim(idle_ms):
            observe(await handle(stream, item, factory, publish))
        while (item := await stream.read()) is not None:
            observe(await handle(stream, item, factory, publish))
    finally:
        await stream.close()
