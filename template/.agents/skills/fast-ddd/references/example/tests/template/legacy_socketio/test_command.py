import pytest

from .command import RoomDenied, stage_update
from .contract import Identity, Notification


@pytest.mark.parametrize(("can_write", "owner"), [(False, "north"), (True, "south")])
async def test_rejects_unauthorized_write_before_opening_a_session(
    can_write: bool, owner: str
) -> None:
    async def unexpected_send(_notification: Notification) -> None:
        pytest.fail("unauthorized write attempted to send")

    with pytest.raises(RoomDenied):
        await stage_update(
            Identity("north", can_read=True, can_write=can_write),
            Notification("41", "change-2", "Ready"),
            owners={"41": owner}.get,
            send=unexpected_send,
        )
