import asyncio
import json
import re
import signal
import ssl
import time
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address
from pathlib import Path
from threading import Thread
from uuid import UUID

import asyncpg
import httpx2
import jwt
import pendulum
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from fast_ddd_adapter.http_client import create_http_client
from fast_ddd_port.auth import JwtVerifier
from fast_ddd_port.settings import JwtSettings
from jwt.algorithms import RSAAlgorithm
from testcontainers.community.postgres import PostgresContainer

from tests.template.runtime_support import (
    assert_port_closed,
    assert_process_group_closed,
    service_process,
    unused_port,
    wait_health,
)
from tests.template.support import isolated_environment, run, service_copy

RECIPE = Path(".agents/skills/fast-ddd/references/recipes/http-sql.md")
SMOKE_PATH = "/_smoke/events"
SERVICE_PATH = "/service-route"
ORGANIZATIONS = (UUID(int=1), UUID(int=2))


@pytest.fixture
def http_sql_service(generated_service: Path, tmp_path: Path) -> Path:
    service = service_copy(generated_service, tmp_path / "service")
    blocks = re.findall(
        r"^```diff\n(.*?)^```$", (service / RECIPE).read_text(), re.MULTILINE | re.DOTALL
    )
    assert len(blocks) == 1
    patch = tmp_path / "http-sql.diff"
    patch.write_text(blocks[0])
    run(service, "git", "apply", str(patch))
    return service


@pytest.mark.parametrize("generated_service", ["path"], indirect=True)
def test_http_sql_recipe_passes_static_checks(http_sql_service: Path) -> None:
    run(http_sql_service, "make", "lint", "typecheck", "imports")


@pytest.fixture
def wired_http_sql_service(http_sql_service: Path) -> Path:
    wiring = http_sql_service / "app/wiring.py"
    source = wiring.read_text()
    stub = "def wire_http(_app: FastAPI) -> None:\n    pass\n"
    assert source.count(stub) == 1
    route = f"""def wire_http(app: FastAPI) -> None:
    @app.get({SERVICE_PATH!r})
    async def service_route() -> dict[str, bool]:
        return {{"wired": True}}
"""
    wiring.write_text(source.replace(stub, route))
    return http_sql_service


def _tls_context(directory: Path, address: str) -> tuple[ssl.SSLContext, Path]:
    now = pendulum.now("UTC")
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "JWKS test CA")])
    base = (
        x509.CertificateBuilder()
        .issuer_name(ca_name)
        .not_valid_before(now.subtract(minutes=5))
        .not_valid_after(now.add(hours=1))
    )
    ca = (
        base.subject_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    certificate = (
        base.subject_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, address)]))
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(IPv4Address(address))]), critical=False
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    ca_path, chain = directory / "ca.pem", directory / "server.pem"
    ca_path.write_bytes(ca.public_bytes(Encoding.PEM))
    chain.write_bytes(
        certificate.public_bytes(Encoding.PEM)
        + server_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(chain)
    chain.unlink()
    return context, ca_path


@contextmanager
def _serve_keys(
    key: rsa.RSAPrivateKey, context: ssl.SSLContext | None, redirect: str | None = None
) -> Generator[tuple[str, list[str]]]:
    jwk = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    body = json.dumps({"keys": [{**jwk, "kid": "smoke"}]}).encode()
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            if self.path != "/jwks.json":
                self.send_error(404)
            elif redirect:
                self.send_response(302)
                self.send_header("Location", redirect)
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        if context:
            server.socket = context.wrap_socket(server.socket, server_side=True)
        scheme = "https" if context else "http"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"{scheme}://127.0.0.1:{server.server_port}/jwks.json", requests
        finally:
            server.shutdown()
            thread.join(timeout=5)


@pytest.fixture
def jwks(tmp_path: Path) -> Generator[tuple[str, rsa.RSAPrivateKey, Path]]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    context, ca = _tls_context(tmp_path, "127.0.0.1")
    with _serve_keys(key, context) as (url, _):
        yield url, key, ca


def http_environment(database_url: str, jwks_url: str) -> dict[str, str]:
    environment = isolated_environment(
        SERVICE_NAME="http-sql-recipe-smoke",
        DATABASE_URL=database_url,
        JWT=json.dumps(
            {
                "issuer": "smoke",
                "audience": "smoke",
                "jwks_url": jwks_url,
                "user_id_claim": "sub",
                "organization_id_claim": "organization_id",
                "permissions_claim": "permissions",
                "permissions_format": "list",
            }
        ),
        PUBLIC_PATHS='["/health/live", "/health/ready", "/openapi.json"]',
        TELEMETRY_EXPORTER="none",
        LOG_LEVEL="INFO",
    )
    return {name: value for name, value in environment.items() if name.upper() != "RABBITMQ_URL"}


async def seed_events(dsn: str) -> None:
    connection = await asyncpg.connect(dsn, timeout=5)
    try:
        await connection.executemany(
            """INSERT INTO domain_event
               (event_id, name, version, organization_id, aggregate_type, doer, body, occurred_at)
               SELECT gen_random_uuid(), 'smoke', 1, $1, 'smoke', '{}', '{}', now()
               FROM generate_series(1, $2::int)""",
            [(organization_id, count) for count, organization_id in enumerate(ORGANIZATIONS, 1)],
        )
    finally:
        await connection.close()


def auth_headers(
    key: rsa.RSAPrivateKey, organization_id: UUID | None, *permissions: str
) -> dict[str, str]:
    token = jwt.encode(
        {
            "iss": "smoke",
            "aud": "smoke",
            "exp": int(time.time()) + 300,
            "sub": "smoke",
            "organization_id": str(organization_id) if organization_id else None,
            "permissions": list(permissions),
        },
        key,
        algorithm="RS256",
        headers={"kid": "smoke"},
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("generated_service", ["path"], indirect=True)
def test_http_sql_recipe_serves_auth_sql_and_reports_database_outage(
    wired_http_sql_service: Path, jwks: tuple[str, rsa.RSAPrivateKey, Path], tmp_path: Path
) -> None:
    service = wired_http_sql_service
    jwks_url, key, ca = jwks
    with PostgresContainer(
        "postgres:18", driver="asyncpg", username="smoke", password="smoke", dbname="smoke"
    ) as postgres:
        environment = http_environment(postgres.get_connection_url(), jwks_url)
        run(
            service,
            "uv",
            "run",
            "--frozen",
            "fast-ddd-alembic",
            "upgrade",
            "heads",
            environment=environment,
        )
        environment["SSL_CERT_FILE"] = str(ca)
        asyncio.run(seed_events(postgres.get_connection_url(driver=None)))
        port = unused_port()
        command = (
            str(service / ".venv/bin/python"),
            "-m",
            "uvicorn",
            "--factory",
            "app.http_sql:create_app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        )
        log = tmp_path / "http-sql.log"
        with (
            service_process(service, command, environment, log) as process,
            httpx2.Client(
                base_url=f"http://127.0.0.1:{port}", timeout=8, trust_env=False
            ) as client,
        ):
            wait_health(port, "api", process, log, api_paths=frozenset({SMOKE_PATH, SERVICE_PATH}))
            service_response = client.get(SERVICE_PATH, headers=auth_headers(key, ORGANIZATIONS[0]))
            assert service_response.status_code == 200
            assert service_response.json() == {"wired": True}
            assert client.get(SMOKE_PATH).status_code == 401
            assert (
                client.get(SMOKE_PATH, headers=auth_headers(key, ORGANIZATIONS[0])).status_code
                == 403
            )
            assert (
                client.get(SMOKE_PATH, headers=auth_headers(key, None, "smoke:read")).status_code
                == 403
            )
            for count, organization_id in enumerate(ORGANIZATIONS, 1):
                response = client.get(
                    SMOKE_PATH, headers=auth_headers(key, organization_id, "smoke:read")
                )
                assert response.status_code == 200, response.text
                assert response.json() == {"eventCount": count}

            postgres.get_wrapped_container().stop(timeout=5)
            assert client.get("/health/ready").status_code == 503
            assert client.get("/health/live").status_code == 200

            shutdown_start = log.stat().st_size
            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=12) == -signal.SIGTERM, log.read_text()
        assert_port_closed(port)
        assert_process_group_closed(process.pid)
        with log.open("rb") as log_stream:
            log_stream.seek(shutdown_start)
            shutdown_records = [json.loads(line) for line in log_stream]
        lifespan_levels = [
            entry["level"]
            for entry in shutdown_records
            if entry.get("logger") == "uvicorn.error"
            and entry.get("code.function") == "shutdown"
            and str(entry.get("code.filepath", "")).endswith("/uvicorn/lifespan/on.py")
        ]
        # Uvicorn logs both the ASGI shutdown request and its successful completion at INFO.
        assert lifespan_levels == ["INFO", "INFO"], shutdown_records


@pytest.mark.parametrize("generated_service", ["path"], indirect=True)
@pytest.mark.parametrize("fail_startup", [False, True], ids=["shutdown", "startup-failure"])
def test_http_sql_recipe_closes_resources_without_starting_other_roles(
    http_sql_service: Path, fail_startup: bool
) -> None:
    run(
        http_sql_service,
        str(http_sql_service / ".venv/bin/python"),
        "-c",
        """
import asyncio
import sys
from contextlib import nullcontext
from unittest.mock import patch

import pytest
from fast_ddd_adapter.infrastructure import infrastructure
from fast_ddd_adapter.observability import Telemetry
from fast_ddd_adapter.tasks import PgQueuerTaskQueue
from faststream.rabbit import RabbitBroker
from httpx2 import AsyncClient
from pgqueuer import PgQueuer
from sqlalchemy.ext.asyncio import AsyncEngine

async def probe():
    fail_startup = sys.argv[1] == "True"
    with (
        patch.object(RabbitBroker, "__init__", side_effect=AssertionError("broker constructed")),
        patch.object(PgQueuerTaskQueue, "__init__", side_effect=AssertionError("queue created")),
        patch.object(PgQueuer, "__init__", side_effect=AssertionError("worker constructed")),
        patch.object(
            AsyncEngine, "dispose", autospec=True, side_effect=AsyncEngine.dispose
        ) as dispose,
        patch.object(
            AsyncClient, "aclose", autospec=True, side_effect=AsyncClient.aclose
        ) as close_http,
        patch.object(
            Telemetry, "shutdown", autospec=True, side_effect=Telemetry.shutdown
        ) as shutdown_telemetry,
    ):
        from app import http_sql

        wire = patch.object(http_sql, "wire_events", side_effect=ValueError("wiring failed"))
        outcome = (
            pytest.raises(ValueError, match="wiring failed") if fail_startup else nullcontext()
        )
        with (wire if fail_startup else nullcontext()), outcome:
            app = http_sql.create_app()
            async with app.router.lifespan_context(app):
                assert not fail_startup
                dispose.assert_not_awaited()
                close_http.assert_not_awaited()
                shutdown_telemetry.assert_not_called()
                assert infrastructure().publisher is None
                assert infrastructure().task_queue is None
        dispose.assert_awaited_once()
        close_http.assert_awaited_once()
        shutdown_telemetry.assert_called_once()
        assert "app.consumer" not in sys.modules
        assert "app.task_worker" not in sys.modules

asyncio.run(probe())
""",
        str(fail_startup),
        environment=http_environment(
            "postgresql+asyncpg://smoke:smoke@127.0.0.1:1/smoke", "https://127.0.0.1:1/jwks.json"
        ),
    )


@pytest.mark.parametrize("case", ["trusted", "unknown-ca", "wrong-host", "redirect"])
async def test_jwks_tls(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    address = "127.0.0.2" if case == "wrong-host" else "127.0.0.1"
    context, ca = _tls_context(tmp_path, address)
    if case == "unknown-ca":
        other = tmp_path / "other"
        other.mkdir()
        _, ca = _tls_context(other, address)
    monkeypatch.setenv("SSL_CERT_FILE", str(ca))
    with (
        _serve_keys(key, None) as (http, plaintext),
        _serve_keys(key, context, http if case == "redirect" else None) as (url, requests),
    ):
        settings = JwtSettings.model_validate_json(http_environment("unused", url)["JWT"])
        token = auth_headers(key, ORGANIZATIONS[0])["Authorization"].removeprefix("Bearer ")
        async with create_http_client("jwks", base_url="", timeout=5.0, retries=0) as client:
            verifier = JwtVerifier(settings, client)
            if case == "trusted":
                assert (await verifier.verify(token)).organization_id == ORGANIZATIONS[0]
            elif case == "redirect":
                with pytest.raises(httpx2.HTTPStatusError) as error:
                    await verifier.verify(token)
                assert error.value.response.status_code == 302
            else:
                with pytest.raises(httpx2.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
                    await verifier.verify(token)
        assert requests == (["/jwks.json"] if case in {"trusted", "redirect"} else [])
        assert not plaintext
