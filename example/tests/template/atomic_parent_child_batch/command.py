from collections.abc import Awaitable, Callable
from functools import partial
from typing import cast

from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import current_session_provider
from redis.asyncio import Redis
from sqlalchemy import text

MAX_ITEMS = 100
MAX_KEY = 2_147_483_647
ATTEMPT_TTL_SECONDS = 60

type Marker = Callable[[str], Awaitable[None]]
type Notify = Callable[[int], Awaitable[None]]


class RequestConflictError(Exception):
    pass


async def mark_redis_attempt(redis: Redis, key: str) -> None:
    await redis.set(key, "attempted", nx=True, ex=ATTEMPT_TTL_SECONDS)


def _valid_key(value: int) -> bool:
    return type(value) is int and 1 <= value <= MAX_KEY


async def create_parent_batch(
    organization_id: int,
    request_key: int,
    item_ids: tuple[int, ...],
    *,
    mark_attempt: Marker,
    notify: Notify,
) -> int:
    if not _valid_key(organization_id) or not _valid_key(request_key):
        raise ValueError("organization and request keys must be positive int32 values")
    if not 1 <= len(item_ids) <= MAX_ITEMS:
        raise ValueError(f"batch must contain 1 to {MAX_ITEMS} items")
    if not all(_valid_key(item_id) for item_id in item_ids) or len(set(item_ids)) != len(item_ids):
        raise ValueError("item IDs must be distinct positive int32 values")
    items = sorted(item_ids)

    provider = current_session_provider()
    if provider.is_active:
        raise RuntimeError("create_parent_batch must own the outermost transaction")

    async def operation() -> int:
        session = provider.session
        scope = {"organization_id": organization_id, "request_key": request_key}
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:organization_id, :request_key)"), scope
        )
        existing = (
            await session.execute(
                text("""
                    SELECT id, item_ids FROM recipe_batch_parent
                    WHERE organization_id = :organization_id AND request_key = :request_key
                """),
                scope,
            )
        ).one_or_none()
        if existing is not None:
            parent_id, recorded_items = cast(tuple[int, list[int]], tuple(existing))
            if recorded_items != items:
                raise RequestConflictError("request key already used with different items")
            return parent_id

        await mark_attempt(f"atomic-batch:{organization_id}:{request_key}")

        parent_id = cast(
            int,
            (
                await session.execute(
                    text("""
                        INSERT INTO recipe_batch_parent (organization_id, request_key, item_ids)
                        VALUES (:organization_id, :request_key, :item_ids)
                        RETURNING id
                    """),
                    {**scope, "item_ids": items},
                )
            ).scalar_one(),
        )
        await session.execute(
            text("""
                INSERT INTO recipe_batch_child (parent_id, item_id)
                SELECT CAST(:parent_id AS bigint), item_id
                FROM unnest(CAST(:item_ids AS int[])) AS items(item_id)
                ORDER BY item_id
            """),
            {"parent_id": parent_id, "item_ids": items},
        )
        await session.execute(
            text("""
                INSERT INTO recipe_batch_result (parent_id, item_id)
                SELECT parent_id, item_id FROM recipe_batch_child
                WHERE parent_id = :parent_id
                ORDER BY item_id
            """),
            {"parent_id": parent_id},
        )
        provider.after_commit(partial(notify, parent_id))
        return parent_id

    return await execute(operation)
