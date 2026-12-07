from collections.abc import Mapping
from datetime import timedelta
from typing import Protocol
from uuid import UUID

from fast_ddd.serialization import JsonValue


class TaskQueue(Protocol):
    """Background work that must not be lost: enqueued in the caller's transaction."""

    async def enqueue(
        self,
        task_name: str,
        data: Mapping[str, JsonValue],
        *,
        organization_id: UUID | None,
        delay: timedelta | None = None,
        dedupe_key: str | None = None,
    ) -> bool:
        """False when a job with the same ``dedupe_key`` is still waiting or running."""
        ...
