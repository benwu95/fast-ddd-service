import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import cast

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .read_through import Cache, JsonValue, read_through

RESTRICTED_REPORT = "restricted"


@dataclass(frozen=True, slots=True)
class Principal:
    tenant: str
    subject: str


class ReportNotFound(LookupError):
    pass


def _report_key(tenant: str, report_id: str) -> str:
    return f"legacy:report:{tenant}:{report_id}"


@dataclass(frozen=True, slots=True)
class ReportRepository:
    engine: AsyncEngine

    async def has_scope(self, principal: Principal, report_id: str) -> bool:
        async with self.engine.connect() as connection:
            allowed = await connection.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM report_grants"
                    " WHERE tenant = :tenant AND report_id = :id AND subject = :subject)"
                ),
                {"tenant": principal.tenant, "id": report_id, "subject": principal.subject},
            )
        return allowed is True

    async def load(self, tenant: str, report_id: str) -> JsonValue:
        async with self.engine.connect() as connection:
            payload = await connection.scalar(
                text("SELECT payload FROM reports WHERE tenant = :tenant AND report_id = :id"),
                {"tenant": tenant, "id": report_id},
            )
        if not isinstance(payload, str):
            raise ReportNotFound
        return cast(JsonValue, json.loads(payload))


async def legacy_update_and_invalidate(
    engine: AsyncEngine, client: Redis, tenant: str, report_id: str, value: JsonValue
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE reports SET payload = :payload WHERE tenant = :tenant AND report_id = :id"
            ),
            {"payload": json.dumps(value), "tenant": tenant, "id": report_id},
        )
    await client.delete(_report_key(tenant, report_id))


@dataclass(frozen=True, slots=True)
class ReportController:
    repository: ReportRepository
    cache: Cache

    async def read[ResponseT](
        self,
        principal: Principal,
        tenant: str,
        report_id: str,
        render: Callable[[JsonValue], ResponseT],
    ) -> ResponseT:
        if tenant != principal.tenant:
            raise ReportNotFound
        if report_id == RESTRICTED_REPORT and not await self.repository.has_scope(
            principal, report_id
        ):
            raise ReportNotFound
        return await read_through(
            self.cache,
            _report_key(principal.tenant, report_id),
            partial(self.repository.load, principal.tenant, report_id),
            render,
        )
