from functools import partial

from fast_ddd_adapter.session import current_session_provider
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .contract import Identity, Notification, RoomOwner, Sender, can_access_room


class RoomDenied(Exception):
    pass


async def _insert(session: AsyncSession, tenant_id: str, update: Notification) -> None:
    await session.execute(
        text("""
            INSERT INTO legacy_update (update_id, tenant_id, room_id, note)
            VALUES (:update_id, :tenant_id, :room_id, :note)
        """),
        {
            "update_id": update.update_id,
            "tenant_id": tenant_id,
            "room_id": update.room,
            "note": update.note,
        },
    )


async def stage_update(
    identity: Identity, update: Notification, *, owners: RoomOwner, send: Sender
) -> None:
    if not identity.can_write or not can_access_room(identity, update.room, owners):
        raise RoomDenied(update.room)
    provider = current_session_provider()
    await _insert(provider.session, identity.tenant_id, update)
    provider.after_commit(partial(send, update))
