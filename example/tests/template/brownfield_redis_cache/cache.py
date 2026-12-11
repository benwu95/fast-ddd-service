import json
import math
from dataclasses import dataclass
from typing import cast

from redis.asyncio import Redis
from redis.exceptions import RedisError

from .read_through import Hit, JsonValue, Lookup, Unavailable

TTL_SECONDS = 120
MAX_VALUE_BYTES = 4096
MAX_DEPTH = 16


@dataclass(frozen=True, slots=True)
class LegacyCache:
    client: Redis

    async def read(self, key: str) -> Lookup:
        raw = await self.client.get(key)
        if raw is None:
            return Unavailable.MISS
        return Hit(cast(JsonValue, json.loads(raw)))

    async def fill(self, key: str, value: JsonValue) -> None:
        raw = json.dumps(value, separators=(",", ":")).encode("ascii")
        await self.client.set(key, raw, ex=TTL_SECONDS, nx=True)


def _bounded_value(value: object, depth: int = 0) -> bool:
    if depth > MAX_DEPTH:
        return False
    if isinstance(value, list):
        return all(_bounded_value(item, depth + 1) for item in cast(list[object], value))
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _bounded_value(item, depth + 1)
            for key, item in cast(dict[object, object], value).items()
        )
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, (str, int, bool))


@dataclass(frozen=True, slots=True)
class AdoptedCache:
    client: Redis

    async def read(self, key: str) -> Lookup:
        try:
            raw: object = await self.client.get(key)
        except RedisError:
            return Unavailable.REDIS_ERROR
        if raw is None:
            return Unavailable.MISS
        if not isinstance(raw, bytes) or len(raw) > MAX_VALUE_BYTES:
            return Unavailable.UNSUPPORTED
        try:
            value: object = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return Unavailable.UNSUPPORTED
        if not _bounded_value(value):
            return Unavailable.UNSUPPORTED
        return Hit(cast(JsonValue, value))

    async def fill(self, key: str, value: JsonValue) -> None:
        if not _bounded_value(value):
            return
        raw = json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode(
            "ascii"
        )
        if len(raw) > MAX_VALUE_BYTES:
            return
        try:
            await self.client.set(key, raw, ex=TTL_SECONDS, nx=True)
        except RedisError:
            # A failed best-effort fill does not discard a rendered origin response.
            return
