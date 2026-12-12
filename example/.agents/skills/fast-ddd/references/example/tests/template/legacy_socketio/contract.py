from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fast_ddd.serialization import JsonValue

SOCKET_PATH = "live/socket.io"
NAMESPACE = "/legacy"
EVENT = "recordChanged"
JOINED = {"joined": True}
DENIED = {"joined": False}


@dataclass(frozen=True)
class Identity:
    tenant_id: str
    can_read: bool
    can_write: bool


type VerifyIdentity = Callable[[str], Awaitable[Identity | None]]
type RoomOwner = Callable[[str], str | None]


def can_access_room(identity: Identity, room: str, owner: RoomOwner) -> bool:
    return bool(room) and owner(room) == identity.tenant_id


@dataclass(frozen=True)
class Notification:
    room: str
    update_id: str
    note: str

    def payload(self) -> JsonValue:
        return {"updateId": self.update_id, "details": {"legacy_note": self.note}}


type Sender = Callable[[Notification], Awaitable[None]]
