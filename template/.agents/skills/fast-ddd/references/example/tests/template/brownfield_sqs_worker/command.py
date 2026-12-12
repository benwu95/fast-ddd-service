from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from fast_ddd.context import current_organization_id
from fast_ddd_adapter.controller import execute
from fast_ddd_adapter.session import current_session_provider
from sqlalchemy import text


class Role(StrEnum):
    PRIMARY = "primary"
    DLQ = "dlq"


@dataclass(frozen=True)
class Command:
    resource_id: int
    job_id: int
    role: Role


@dataclass(frozen=True)
class _WorkItems:
    organization_id: UUID
    resource_id: int

    async def lock_parent(self) -> str:
        result = await current_session_provider().session.execute(
            text("""
                SELECT status FROM work_item
                WHERE organization_id = :org AND resource_id = :resource AND part = 0
                FOR UPDATE
            """),
            {"org": self.organization_id, "resource": self.resource_id},
        )
        return str(result.scalar_one())

    async def finish(self, job_id: int, status: str) -> None:
        await current_session_provider().session.execute(
            text("""
                UPDATE work_item SET job_id = :job, status = :status, writes = writes + 1
                WHERE organization_id = :org AND resource_id = :resource
            """),
            {
                "org": self.organization_id,
                "resource": self.resource_id,
                "job": job_id,
                "status": status,
            },
        )


async def _apply(command: Command, items: _WorkItems) -> None:
    if await items.lock_parent() == "pending":
        await items.finish(command.job_id, "done" if command.role == Role.PRIMARY else "failed")


async def handle(command: Command) -> None:
    organization = current_organization_id()
    if organization is None:
        raise ValueError("organization required")
    items = _WorkItems(organization, command.resource_id)
    await execute(lambda: _apply(command, items))
