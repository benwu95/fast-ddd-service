import argparse
import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from fast_ddd.context import User, unit_of_work_context
from fast_ddd_adapter.session import SessionProvider, session_provider_scope
from fast_ddd_port.models import MessageModel
from pydantic import BaseModel, Field, StrictInt, StrictStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .command import Command, Role, handle

WAIT_SECONDS = 10
VISIBILITY_SECONDS = 30
HEARTBEAT_SECONDS = 10
REQUEST_TIMEOUT = 5
logger = logging.getLogger(__name__)


class Job(MessageModel):
    organization_id: UUID
    resource_id: StrictInt
    job_id: StrictInt


@dataclass(frozen=True)
class Delivery:
    receipt: str
    body: str


class Transport(Protocol):
    async def attributes(self, url: str) -> Mapping[str, str]: ...
    async def receive(self, url: str, wait: int, visibility: int) -> Delivery | None: ...
    async def extend(self, url: str, receipt: str, visibility: int) -> None: ...
    async def delete(self, url: str, receipt: str) -> None: ...


class _Policy(BaseModel):
    target: StrictStr = Field(alias="deadLetterTargetArn")
    count: StrictInt | StrictStr = Field(alias="maxReceiveCount")


@dataclass(frozen=True)
class _Settings:
    role: Role
    primary_url: str
    dlq_url: str
    primary_arn: str
    dlq_arn: str
    max_receive_count: int

    @property
    def url(self) -> str:
        return self.primary_url if self.role == Role.PRIMARY else self.dlq_url


def _settings(argv: Sequence[str], environ: Mapping[str, str]) -> _Settings:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    for name in ("role", "primary_url", "dlq_url", "primary_arn", "dlq_arn", "max_receive_count"):
        parser.add_argument("--" + name.replace("_", "-"))
    args = vars(parser.parse_args(argv))

    def value(name: str, default: str | None = None) -> str:
        key = "SQS_" + name.upper()
        selected = args[name] if args[name] is not None else environ.get(key, default)
        if not isinstance(selected, str) or not selected.strip() or selected.strip() != selected:
            raise ValueError(f"invalid or missing {key}")
        return selected

    settings = _Settings(
        Role(value("role", "primary")),
        value("primary_url"),
        value("dlq_url"),
        value("primary_arn"),
        value("dlq_arn"),
        int(value("max_receive_count")),
    )
    if (
        settings.primary_url == settings.dlq_url
        or settings.primary_arn == settings.dlq_arn
        or settings.max_receive_count < 1
    ):
        raise ValueError("invalid queue pair or receive count")
    return settings


async def _check_queues(client: Transport, settings: _Settings) -> None:
    async with asyncio.timeout(REQUEST_TIMEOUT):
        primary = await client.attributes(settings.primary_url)
        dead = await client.attributes(settings.dlq_url)
    policy = _Policy.model_validate_json(primary.get("RedrivePolicy", ""))
    if (
        primary.get("QueueArn") != settings.primary_arn
        or dead.get("QueueArn") != settings.dlq_arn
        or policy.target != settings.dlq_arn
        or str(policy.count) != str(settings.max_receive_count)
    ):
        raise ValueError("unexpected queue identity or redrive policy")


async def _heartbeat(client: Transport, url: str, receipt: str, finished: asyncio.Event) -> None:
    while not finished.is_set():
        try:
            await asyncio.wait_for(finished.wait(), HEARTBEAT_SECONDS)
        except TimeoutError:
            try:
                async with asyncio.timeout(REQUEST_TIMEOUT):
                    await client.extend(url, receipt, VISIBILITY_SECONDS)
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    raise
                # TaskGroup ignores cancellation of a child, including a cancelled SDK wait.
                raise RuntimeError("visibility renewal interrupted") from None


async def _process(
    client: Transport,
    settings: _Settings,
    delivery: Delivery,
    factory: async_sessionmaker[AsyncSession],
) -> None:
    job = Job.model_validate_json(delivery.body)
    finished = asyncio.Event()
    async with asyncio.TaskGroup() as tasks:
        heartbeat = tasks.create_task(_heartbeat(client, settings.url, delivery.receipt, finished))
        try:
            with (
                unit_of_work_context(
                    user=User(id=f"sqs:{settings.role}"), organization_id=job.organization_id
                ),
                session_provider_scope(SessionProvider(factory)),
            ):
                await handle(Command(job.resource_id, job.job_id, settings.role))
        finally:
            finished.set()
    heartbeat.result()
    async with asyncio.timeout(REQUEST_TIMEOUT):
        await client.delete(settings.url, delivery.receipt)


async def main(
    argv: Sequence[str],
    *,
    environ: Mapping[str, str],
    dsn: str,
    connect: Callable[[], AbstractAsyncContextManager[Transport]],
    stop: asyncio.Event,
) -> None:
    settings = _settings(argv, environ)
    engine = create_async_engine(
        dsn,
        connect_args={
            "timeout": 5,
            "server_settings": {
                "application_name": "sqs-recipe",
                "lock_timeout": "8s",
                "statement_timeout": "10s",
            },
        },
    )
    try:
        async with connect() as client:
            await _check_queues(client, settings)
            factory = async_sessionmaker(engine)
            while not stop.is_set():
                async with asyncio.timeout(WAIT_SECONDS + REQUEST_TIMEOUT):
                    delivery = await client.receive(settings.url, WAIT_SECONDS, VISIBILITY_SECONDS)
                if stop.is_set() or delivery is None:
                    continue
                try:
                    await _process(client, settings, delivery, factory)
                except Exception as error:
                    logger.warning(
                        "SQS delivery unconfirmed (%s): %s", settings.role, type(error).__name__
                    )
    finally:
        await engine.dispose()
