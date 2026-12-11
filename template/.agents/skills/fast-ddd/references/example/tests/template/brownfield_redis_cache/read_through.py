from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None


@dataclass(frozen=True, slots=True)
class Hit:
    value: JsonValue


class Unavailable(Enum):
    MISS = "miss"
    UNSUPPORTED = "unsupported"
    REDIS_ERROR = "redis_error"


type Lookup = Hit | Unavailable


class UnencodableValue(ValueError):
    pass


class Cache(Protocol):
    async def read(self, key: str) -> Lookup: ...

    async def fill(self, key: str, value: JsonValue) -> None: ...


async def read_through[ResponseT](
    cache: Cache,
    key: str,
    load: Callable[[], Awaitable[JsonValue]],
    render: Callable[[JsonValue], ResponseT],
) -> ResponseT:
    cached = await cache.read(key)
    if isinstance(cached, Hit):
        try:
            return render(cached.value)
        except UnencodableValue:
            pass
    value = await load()
    response = render(value)
    if cached is Unavailable.MISS:
        await cache.fill(key, value)
    return response
