from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .controller import Event, Publish, confirm, sent
from .stream import Delivery, Stream
from .worker import MAX_DELIVERIES, Message, Receipt, apply_event


async def dispatch(client: Redis, event: Event) -> None:
    await client.xadd(
        "postings",
        {
            "organizationId": str(event.organization_id),
            "eventId": str(event.event_id),
            "delta": str(event.delta),
        },
    )


async def handle_required(
    stream: Stream,
    item: Delivery,
    factory: async_sessionmaker[AsyncSession],
    send: Publish,
    analytics: Publish,
) -> Receipt:
    if not await stream.heartbeat(item):
        return Receipt("stale", False)
    event = Message.model_validate(item.fields).event()
    applied = False
    if item.attempt <= MAX_DELIVERIES:
        applied = await apply_event(event, factory, analytics, required=True)

    if not await sent(factory, event):
        if not await stream.heartbeat(item):
            return Receipt("stale", False)
        await send(event)
        await confirm(factory, event)
    return Receipt("applied" if applied else "duplicate", await stream.ack(item))
