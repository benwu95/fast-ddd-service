import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from math import isfinite
from typing import Protocol, override
from urllib.parse import urlsplit

from fast_ddd.serialization import JsonValue
from redis.asyncio import Redis
from redis.asyncio.client import PubSub

from .contract import EVENT, NAMESPACE, Notification
from .sdk import AsyncRedisManager

_LOG = logging.getLogger(__name__)
_CLOSE_TIMEOUT = 5


async def close_step(name: str, close: Callable[[], Awaitable[None]]) -> None:
    try:
        async with asyncio.timeout(_CLOSE_TIMEOUT):
            await close()
    except Exception:
        _LOG.exception("Socket.IO shutdown failed: %s", name)
        raise


class _OwnedRedisManager(AsyncRedisManager):
    def __init__(
        self, url: str, channel: str, redis: Redis, pubsub: PubSub | None, *, write_only: bool
    ) -> None:
        super().__init__(url, channel=channel, write_only=write_only, logger=_LOG)
        self.redis = redis
        self.pubsub = pubsub
        self.thread = None

    @override
    def _redis_connect(self) -> None:
        # redis-py reconnects the owned pool without replacing a PubSub in active use.
        self.connected = True

    async def stop_listener(self) -> None:
        if self.thread is not None:
            self.thread.cancel()
            (outcome,) = await asyncio.gather(self.thread, return_exceptions=True)
            if isinstance(outcome, Exception):
                raise outcome


@asynccontextmanager
async def managed_redis(
    url: str, channel: str, *, write_only: bool = False
) -> AsyncGenerator[AsyncRedisManager]:
    if urlsplit(url).scheme not in {"redis", "rediss"}:
        raise ValueError("expected a redis:// or rediss:// URL")
    if not channel:
        raise ValueError("expected a service-specific Redis channel")
    async with AsyncExitStack() as stack:
        redis = Redis.from_url(url)  # pyright: ignore[reportUnknownMemberType]
        stack.push_async_callback(close_step, "Redis pool", redis.aclose)
        pubsub = (
            None if write_only else redis.pubsub(ignore_subscribe_messages=True)  # pyright: ignore[reportUnknownMemberType]
        )
        if pubsub is not None:
            stack.push_async_callback(close_step, "Redis PubSub", pubsub.aclose)
        manager = _OwnedRedisManager(url, channel, redis, pubsub, write_only=write_only)
        stack.push_async_callback(close_step, "Redis listener", manager.stop_listener)
        yield manager


class _Emitter(Protocol):
    async def emit(self, event: str, data: JsonValue, *, namespace: str, room: str) -> None: ...


class LegacySender:
    def __init__(self, emitter: _Emitter, *, timeout: float = 2.0) -> None:
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("emit timeout must be positive and finite")
        self._emitter = emitter
        self._timeout = timeout

    async def __call__(self, notification: Notification) -> None:
        if not notification.room:
            raise ValueError("a notification requires a room")
        async with asyncio.timeout(self._timeout):
            await self._emitter.emit(
                EVENT, notification.payload(), namespace=NAMESPACE, room=notification.room
            )
