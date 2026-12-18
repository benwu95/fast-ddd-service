import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import patch

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from fast_ddd.errors import DomainError, ErrorKind
from fast_ddd.serialization import to_json
from fast_ddd_devtools.error_catalog import build_catalog, main
from fast_ddd_port.auth import JwksCache
from fast_ddd_port.models import MessageModel, RequestModel, ResponseModel
from fast_ddd_port.problems import domain_problem, install_problem_handlers
from fast_ddd_port.settings import KernelSettings, load_settings
from tests.port.app_under_test import JWT_SETTINGS


def test_settings_fail_without_jwt_claim_names() -> None:
    env = {
        "SERVICE_NAME": "svc",
        "DATABASE_URL": "postgresql+asyncpg://x/y",
        "JWT__ISSUER": "iss",
        "JWT__AUDIENCE": "aud",
        "JWT__JWKS_URL": "https://jwks",
    }
    with patch.dict(os.environ, env, clear=True), pytest.raises(ValidationError) as error:
        load_settings(KernelSettings)

    missing = {e["loc"][-1] for e in error.value.errors() if e["type"] == "missing"}
    assert missing == {
        "user_id_claim",
        "organization_id_claim",
        "permissions_claim",
        "permissions_format",
    }


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("ttl", [None, 1, 0, -1])
def test_jwks_cache_lifetime_from_settings(nested: bool, ttl: int | None) -> None:
    jwt = JWT_SETTINGS.model_dump(exclude={"jwks_cache_seconds"})
    env = {"SERVICE_NAME": "svc", "DATABASE_URL": "postgresql+asyncpg://x/y"}
    if ttl is not None:
        if nested:
            env["JWT__JWKS_CACHE_SECONDS"] = str(ttl)
        else:
            jwt["jwks_cache_seconds"] = ttl
    env["JWT"] = json.dumps(jwt)
    with patch.dict(os.environ, env, clear=True):
        if ttl is None or ttl > 0:
            assert load_settings(KernelSettings).jwt.jwks_cache_seconds == (ttl or 300)
        else:
            with pytest.raises(ValidationError, match="jwks_cache_seconds"):
                load_settings(KernelSettings)


@pytest.mark.parametrize("ttl", [0, -1])
async def test_direct_jwks_cache_rejects_nonpositive_ttl(ttl: int) -> None:
    async with httpx2.AsyncClient() as client:
        with pytest.raises(ValueError, match="jwks_cache_seconds"):
            JwksCache(JWT_SETTINGS.jwks_url, client, ttl)


def test_catalog_lists_kernel_domain_and_aggregate_codes(tmp_path: Path) -> None:
    output = tmp_path / "errors.json"

    assert main(["tests.adapter.models", "--output", str(output)]) == 0

    entries: dict[str, dict[str, Any]] = {e["code"]: e for e in json.loads(output.read_text())}
    assert entries["auth.token_expired"]["status"] == 401
    assert entries["kernel_test.order.already_voided"]["params"] == ["orderId"]
    assert entries["kernel_test.order.not_found"]["status"] == 404
    assert [e["code"] for e in build_catalog()] == sorted(entries)


@dataclass
class NumberedFieldInvalid(DomainError):
    code: ClassVar[str] = "kernel_test.numbered_field_invalid"
    kind: ClassVar[ErrorKind] = ErrorKind.INVALID
    message: ClassVar[str] = "Invalid {line1A} for {postalCode}"

    line_1a: str
    postal_code: str


def test_error_params_catalog_and_wire_aliases_share_canonical_names() -> None:
    error = NumberedFieldInvalid("bad", "123")
    expected = {"line1A": "bad", "postalCode": "123"}
    entry = next(entry for entry in build_catalog() if entry["code"] == error.code)
    assert entry["params"] == list(expected)
    assert error.params() == expected
    assert to_json(error, camel_case=True) == expected
    assert error.detail() == "Invalid bad for 123"
    assert domain_problem(error).params == expected

    class Request(RequestModel):
        line_1a: str
        postal_code: str

    class Message(MessageModel):
        line_1a: str
        postal_code: str

    class Response(ResponseModel):
        line_1a: str
        postal_code: str

    assert Request.model_validate(expected).line_1a == "bad"
    assert Message.model_validate(expected).line_1a == "bad"
    assert Response(line_1a="bad", postal_code="123").model_dump() == expected


async def test_numbered_error_field_returns_invalid_problem_over_http() -> None:
    app = FastAPI()
    install_problem_handlers(app)

    @app.get("/numbered")
    async def reject_numbered_field() -> None:
        raise NumberedFieldInvalid("bad", "123")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        response = await client.get("/numbered")
    assert response.status_code == 422, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["params"] == {"line1A": "bad", "postalCode": "123"}
    assert response.json()["detail"] == "Invalid bad for 123"


@pytest.mark.parametrize("source", ["JWT", "JWT__JWKS_URL"])
@pytest.mark.parametrize(
    "url",
    [
        "https://issuer.test/keys",
        "HTTPS://issuer.test:443/keys?a=@example",
        "https://[::1]:8443/keys",
        "https://例子.test/keys",
        "https://127.0.0.1:443/keys",
    ],
)
def test_jwks_settings_preserve_https_url(source: str, url: str) -> None:
    assert _load_jwks_settings(source, url).jwt.jwks_url == url


@pytest.mark.parametrize("source", ["JWT", "JWT__JWKS_URL"])
@pytest.mark.parametrize(
    "url",
    [
        "http://issuer.test/keys",
        "https:///keys",
        "invalid",
        "/relative",
        "http://127.0.0.1/keys",
        "https://issuer.test:",
        "https://issuer.test:0",
        "https://issuer.test:65536",
        "https://issuer.test:xyz",
        "https://@issuer.test",
        "https://user:private-value@issuer.test",
        "https://issuer.test/keys#",
        "https://issuer.test/keys#private-value",
        "https://.bad..name/keys",
        "https://-bad.test/keys",
        "https://issuer.test/bad path",
        "https://issuer.test\\keys",
        "https://issuer.test/\nkeys",
        "https://127.1/keys",
    ],
)
def test_jwks_settings_fail_offline_without_echoing_input(source: str, url: str) -> None:
    with pytest.raises(ValidationError) as raised:
        _load_jwks_settings(source, url)
    assert [error["loc"] for error in raised.value.errors()] == [("jwt", "jwks_url")]
    assert "private-value" not in str(raised.value)
    assert "input_value" not in str(raised.value)


def _load_jwks_settings(source: str, url: str) -> KernelSettings:
    jwt = {
        "issuer": "private-value",
        "audience": "test",
        "jwks_url": url,
        "user_id_claim": "sub",
        "organization_id_claim": "org",
        "permissions_claim": "scope",
        "permissions_format": "list",
    }
    env = {"SERVICE_NAME": "svc", "DATABASE_URL": "unused"}
    if source == "JWT":
        env["JWT"] = json.dumps(jwt)
    else:
        env.update({f"JWT__{name.upper()}": value for name, value in jwt.items()})
    with (
        patch.dict(os.environ, env, clear=True),
        patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS lookup")),
        patch("socket.socket.connect", side_effect=AssertionError("unexpected connection")),
    ):
        return load_settings(KernelSettings)
