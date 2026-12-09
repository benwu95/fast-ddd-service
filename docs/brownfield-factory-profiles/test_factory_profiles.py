from dataclasses import fields
from inspect import Parameter, signature
from os import environ
from unittest.mock import Mock

import httpx2
import pytest
from fast_ddd_port.settings import JwtSettings
from faststream.rabbit import RabbitBroker
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.bootstrap import Runtime
from app.factory_profiles import (
    ALL_CURRENT,
    LEGACY,
    WITH_EXPORT,
    AdoptionRuntime,
    AdoptionSettings,
    Feature,
    create_app,
)
from app.wiring import Closer

LEGACY_OPERATIONS = {("GET", "/orders")}
EXPORT_OPERATION = {("POST", "/orders/export")}
HISTORY_OPERATION = {("GET", "/orders/history")}
HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
JWT = JwtSettings(
    issuer="https://issuer.test",
    audience="factory-profile-tests",
    jwks_url="https://issuer.test/jwks",
    user_id_claim="sub",
    organization_id_claim="org",
    permissions_claim="scope",
    permissions_format="space_separated",
)


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> AdoptionSettings:
    for name in tuple(environ):
        if name.casefold() == "adoption_export_limit":
            monkeypatch.delenv(name)
    return AdoptionSettings(
        service_name="orders",
        database_url="postgresql+asyncpg://localhost/orders",
        jwt=JWT,
    )


@pytest.mark.parametrize(
    ("profile", "expected"),
    [
        pytest.param(LEGACY, LEGACY_OPERATIONS, id="legacy"),
        pytest.param(WITH_EXPORT, LEGACY_OPERATIONS | EXPORT_OPERATION, id="with-export"),
        pytest.param(
            ALL_CURRENT, LEGACY_OPERATIONS | EXPORT_OPERATION | HISTORY_OPERATION, id="all-current"
        ),
    ],
)
def test_public_operations(
    profile: frozenset[Feature], expected: set[tuple[str, str]], settings: AdoptionSettings
) -> None:
    paths: dict[str, dict[str, object]] = create_app(profile, settings).openapi()["paths"]
    assert {
        (method.upper(), path)
        for path, item in paths.items()
        for method in item.keys() & HTTP_METHODS
    } == expected


async def test_legacy_response_stays_the_same(settings: AdoptionSettings) -> None:
    app = create_app(LEGACY, settings)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://orders.test"
    ) as client:
        response = await client.get("/orders")
        assert response.status_code == 200
        assert response.json() == {"status": "available"}
        response = await client.post("/orders/export")
        assert response.status_code == 404
        assert response.headers["content-type"] == "application/problem+json"
        problem = response.json()
        assert problem["type"] == "/problems/request.route_not_found"
        assert problem["title"] == "Route not found"
        assert problem["status"] == 404


@pytest.mark.parametrize("limit", [25, 75])
async def test_new_export_uses_the_configured_limit(limit: int) -> None:
    settings = AdoptionSettings(
        service_name="orders",
        database_url="postgresql+asyncpg://localhost/orders",
        jwt=JWT,
        adoption_export_limit=limit,
    )
    app = create_app(WITH_EXPORT, settings)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://orders.test"
    ) as client:
        response = await client.post("/orders/export")
    assert response.status_code == 200
    assert response.json() == {"limit": limit}


def test_runtime_keeps_old_positionals_and_accepts_a_named_resource(
    settings: AdoptionSettings,
) -> None:
    engine = Mock(spec=AsyncEngine)
    session_factory = Mock(spec=async_sessionmaker)
    broker = Mock(spec=RabbitBroker)
    closers: list[Closer] = []
    old = Runtime(settings, engine, session_factory, broker, closers)
    without_metrics = AdoptionRuntime(settings, engine, session_factory, broker, closers)
    events: list[str] = []
    metrics = events.append
    with_metrics = AdoptionRuntime(
        settings, engine, session_factory, broker, closers, metrics=metrics
    )

    original_fields = ("settings", "engine", "session_factory", "broker", "closers")
    assert tuple(field.name for field in fields(Runtime)) == original_fields
    assert tuple(field.name for field in fields(AdoptionRuntime)) == (*original_fields, "metrics")
    assert tuple(signature(AdoptionRuntime).parameters.values())[:-1] == tuple(
        signature(Runtime).parameters.values()
    )
    parameter = signature(AdoptionRuntime).parameters["metrics"]
    assert parameter.kind is Parameter.KEYWORD_ONLY
    assert parameter.default is None

    for name in original_fields:
        assert getattr(without_metrics, name) is getattr(old, name)
        assert getattr(with_metrics, name) is getattr(old, name)
    assert without_metrics.metrics is None
    assert with_metrics.metrics is metrics


def test_optional_setting_default(settings: AdoptionSettings) -> None:
    assert settings.adoption_export_limit == 100


@pytest.mark.parametrize("limit", [1, 1000])
def test_optional_setting_accepts_bounds(limit: int) -> None:
    settings = AdoptionSettings(
        service_name="orders",
        database_url="postgresql+asyncpg://localhost/orders",
        jwt=JWT,
        adoption_export_limit=limit,
    )
    assert settings.adoption_export_limit == limit


@pytest.mark.parametrize("limit", [0, 1001])
def test_optional_setting_rejects_out_of_range_values(limit: int) -> None:
    with pytest.raises(ValidationError) as error:
        AdoptionSettings(
            service_name="orders",
            database_url="postgresql+asyncpg://localhost/orders",
            jwt=JWT,
            adoption_export_limit=limit,
        )
    assert [item["loc"] for item in error.value.errors()] == [("adoption_export_limit",)]
