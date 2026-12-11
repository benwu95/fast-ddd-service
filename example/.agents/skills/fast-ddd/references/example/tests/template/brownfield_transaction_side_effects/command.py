from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial

from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import current_session_provider
from sqlalchemy import text

type Notify = Callable[[int], Awaitable[None]]


@dataclass(frozen=True)
class Write:
    id: int
    account_id: int = 1


async def stage_write(
    items: tuple[Write, ...],
    *,
    notify_before_commit: Notify,
    notify_best_effort: Notify,
) -> tuple[int, ...]:
    provider = current_session_provider()
    for item in items:
        await provider.session.execute(
            text("INSERT INTO recipe_write (id, account_id) VALUES (:id, :account_id)"),
            {"id": item.id, "account_id": item.account_id},
        )
        await notify_before_commit(item.id)
        provider.after_commit(partial(notify_best_effort, item.id))
    return tuple(item.id for item in items)


async def write_and_notify(
    items: tuple[Write, ...],
    *,
    notify_before_commit: Notify,
    notify_best_effort: Notify,
    notify_required: Notify,
) -> tuple[int, ...]:
    if current_session_provider().is_active:
        raise RuntimeError("write_and_notify must own the outermost transaction")

    ids = await execute(
        partial(
            stage_write,
            items,
            notify_before_commit=notify_before_commit,
            notify_best_effort=notify_best_effort,
        )
    )
    for item_id in ids:
        await notify_required(item_id)
    return ids
