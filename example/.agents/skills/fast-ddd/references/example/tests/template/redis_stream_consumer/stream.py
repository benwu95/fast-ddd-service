from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError

KEY = "orders"
GROUP = "billing"

# A previous delivery can have the same owner after A -> B -> A.
_IF_CURRENT = """
local group, owner, id, attempt, action = unpack(ARGV)
local row = redis.call('XPENDING', KEYS[1], group, id, id, 1)[1]
if not row or row[2] ~= owner or row[4] ~= tonumber(attempt) then return 0 end
if action == 'ack' then
    return redis.call('XACK', KEYS[1], group, id)
end
return #redis.call('XCLAIM', KEYS[1], group, owner, 0, id, 'JUSTID')
"""

_REMOVE_EMPTY = """
local group, owner = unpack(ARGV)
if #redis.call('XPENDING', KEYS[1], group, '-', '+', 1, owner) > 0 then return 0 end
redis.call('XGROUP', 'DELCONSUMER', KEYS[1], group, owner)
return 1
"""


class _Scripts(Protocol):
    async def eval(self, script: str, keys: int, *args: str) -> int: ...


@dataclass(frozen=True)
class Delivery:
    id: str
    fields: dict[str, str]
    attempt: int


@dataclass(frozen=True)
class Stream:
    client: Redis
    owner: str

    async def ensure_group(self) -> None:
        try:
            await self.client.xgroup_create(KEY, GROUP, id="$", mkstream=True)
        except ResponseError as error:
            if not str(error).startswith("BUSYGROUP "):
                raise

    async def read(self) -> Delivery | None:
        streams = await self.client.xreadgroup(GROUP, self.owner, {KEY: ">"}, count=1)
        if not streams:
            return None
        entry, fields = streams[0][1][0]
        return Delivery(entry, fields, 1)

    async def reclaim(self, idle_ms: int) -> AsyncIterator[Delivery]:
        cursor = "0-0"
        while True:
            cursor, entries, deleted = await self.client.xautoclaim(
                KEY, GROUP, self.owner, idle_ms, cursor, count=1
            )
            if deleted:
                raise RuntimeError(f"pending entries trimmed before ACK: {deleted}")
            for entry, fields in entries:
                rows = await self.client.xpending_range(KEY, GROUP, entry, entry, 1)
                if rows and rows[0]["consumer"] == self.owner:
                    yield Delivery(entry, fields, rows[0]["times_delivered"])
            if cursor == "0-0":
                return

    async def _run(self, script: str, *args: str) -> bool:
        return await cast(_Scripts, self.client).eval(script, 1, KEY, GROUP, self.owner, *args) == 1

    async def heartbeat(self, item: Delivery) -> bool:
        return await self._run(_IF_CURRENT, item.id, str(item.attempt), "heartbeat")

    async def ack(self, item: Delivery) -> bool:
        return await self._run(_IF_CURRENT, item.id, str(item.attempt), "ack")

    async def close(self) -> bool:
        return await self._run(_REMOVE_EMPTY)
