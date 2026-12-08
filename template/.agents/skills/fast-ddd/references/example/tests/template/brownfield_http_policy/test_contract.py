import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from typing import Literal
from uuid import UUID

import httpx2
import pytest
from fast_ddd.context import current_organization_id, current_trace_id, current_user
from fast_ddd_adapter.infrastructure import create_session_factory
from fast_ddd_adapter.observability import JsonFormatter, build_telemetry
from fast_ddd_adapter.session import current_session_provider
from fast_ddd_port.auth import current_principal
from fast_ddd_port.settings import JwtSettings
from fast_ddd_port.testing import TokenFactory
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from pydantic import JsonValue, TypeAdapter
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import Message, Receive, Scope, Send

from .app import KernelRuntime, RecordInput, RecordReceipt, create_app, save_record

ORIGIN = "https://legacy.example.test"
ROUTE = "/records/{record_id}"
URL = "/records/sample"
ORGANIZATION_ID = UUID("9e5477f8-d78e-4d7a-9464-cc093f563549")
USER_ID = "synthetic-jwt-claim"
COOKIE = "session=synthetic-cookie-value"
JWT_SETTINGS = JwtSettings(
    issuer="https://issuer.example.test",
    audience="legacy-api",
    jwks_url="https://issuer.example.test/jwks",
    user_id_claim="sub",
    organization_id_claim="org",
    permissions_claim="scope",
    permissions_format="space_separated",
)
JSON = {"content-type": "application/json"}
MULTIPART = {"content-type": "multipart/form-data; boundary=example"}
MULTIPART_BODY = (
    b'--example\r\nContent-Disposition: form-data; name="file"; filename="hello.txt"\r\n'
    b"Content-Type: text/plain\r\n\r\nhello\r\n--example--\r\n"
)
VALID_JSON = b'{"data":{"name":"hello"}}'
RECEIPT = b'{"recordId":"sample","name":"hello"}'
MISSING = b'{"code":"request.invalid","reason":"missing"}'
MALFORMED = b'{"code":"request.invalid","reason":"json_invalid"}'
INVALID_CHALLENGE = 'Bearer error="invalid_token"'
STABLE_HEADERS = (
    "access-control-allow-credentials",
    "access-control-allow-headers",
    "access-control-allow-methods",
    "access-control-allow-origin",
    "access-control-expose-headers",
    "access-control-max-age",
    "content-type",
    "vary",
    "www-authenticate",
    "x-record-id",
)


@dataclass(frozen=True)
class Wire:
    status: int
    body: bytes
    headers: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class Case:
    method: str
    expected: Wire
    path: str = URL
    auth: Literal["valid", "expired", "invalid", "absent"] = "valid"
    headers: dict[str, str] = field(default_factory=dict[str, str])
    body: bytes | None = None


def json_wire(status: int, body: bytes, *, challenge: str | None = None) -> Wire:
    headers = {"content-type": ("application/json",), "vary": ("Origin",)}
    if challenge is not None:
        headers["www-authenticate"] = (challenge,)
    return Wire(status, body, headers)


def attachment_wire(
    body: bytes, *, cross_origin: bool = False, record_header: str = "sample"
) -> Wire:
    headers = {
        "content-type": ("application/octet-stream",),
        "vary": ("Accept-Encoding, X-Legacy, Origin",),
        "x-record-id": (record_header,),
    }
    if cross_origin:
        headers |= {
            "access-control-allow-credentials": ("true",),
            "access-control-allow-origin": (ORIGIN,),
            "access-control-expose-headers": ("X-Trace-Id, X-Record-Id",),
        }
    return Wire(200, body, headers)


CASES = [
    pytest.param(
        Case(
            "OPTIONS",
            Wire(
                200,
                b"OK",
                {
                    "access-control-allow-credentials": ("true",),
                    "access-control-allow-headers": (
                        "Accept, Accept-Language, Authorization, Content-Language, Content-Type",
                    ),
                    "access-control-allow-methods": ("PUT, POST",),
                    "access-control-allow-origin": (ORIGIN,),
                    "access-control-max-age": ("600",),
                    "content-type": ("text/plain; charset=utf-8",),
                    "vary": (
                        "Origin, Access-Control-Request-Method, Access-Control-Request-Headers, "
                        "Access-Control-Request-Private-Network",
                    ),
                },
            ),
            auth="absent",
            headers={
                "origin": ORIGIN,
                "access-control-request-method": "PUT",
                "access-control-request-headers": "authorization,content-type",
            },
        ),
        id="put-preflight",
    ),
    pytest.param(
        Case("PUT", attachment_wire(MULTIPART_BODY), headers=MULTIPART, body=MULTIPART_BODY),
        id="multipart-vary-without-origin",
    ),
    pytest.param(
        Case(
            "PUT",
            attachment_wire(MULTIPART_BODY, cross_origin=True),
            headers={**MULTIPART, "origin": ORIGIN},
            body=MULTIPART_BODY,
        ),
        id="cors-merges-vary-lines",
    ),
    pytest.param(Case("PUT", attachment_wire(b"")), id="bodyless-put"),
    pytest.param(
        Case(
            "PUT",
            attachment_wire(b"", record_header="%E4%B8%AD%E6%96%87"),
            path="/records/中文",
        ),
        id="unicode-record-id",
    ),
    pytest.param(Case("POST", json_wire(422, MISSING)), id="missing-required-json"),
    pytest.param(
        Case("POST", json_wire(200, RECEIPT), headers=JSON, body=VALID_JSON),
        id="valid-required-json",
    ),
    pytest.param(Case("POST", json_wire(422, MISSING), headers=JSON, body=b"null"), id="json-null"),
    pytest.param(Case("POST", json_wire(422, MISSING), headers=JSON, body=b""), id="empty-json"),
    pytest.param(
        Case("POST", json_wire(422, MALFORMED), headers=JSON, body=b"{"), id="malformed-json"
    ),
    pytest.param(
        Case(
            "POST",
            json_wire(401, b'{"code":"auth.token_invalid"}', challenge=INVALID_CHALLENGE),
            auth="invalid",
            headers=JSON,
            body=b"{",
        ),
        id="invalid-token-before-json",
    ),
    pytest.param(
        Case(
            "POST",
            json_wire(401, b'{"code":"auth.token_expired"}', challenge=INVALID_CHALLENGE),
            auth="expired",
            headers=JSON,
            body=b"{",
        ),
        id="expired-token-before-json",
    ),
    pytest.param(
        Case(
            "POST",
            json_wire(401, b'{"code":"auth.unauthenticated"}', challenge="Bearer"),
            auth="absent",
            headers=JSON,
            body=b"{",
        ),
        id="missing-token-before-json",
    ),
    pytest.param(
        Case("POST", json_wire(404, b'{"detail":"Not Found"}'), "/unknown", auth="invalid"),
        id="unmatched-route-before-route-auth",
    ),
]


@pytest.fixture(scope="module")
def tokens() -> TokenFactory:
    return TokenFactory(JWT_SETTINGS)


def synthetic_token(tokens: TokenFactory, *, expires_in: int = 300) -> str:
    return tokens.token(organization_id=ORGANIZATION_ID, user_id=USER_ID, expires_in=expires_in)


def jwks(tokens: TokenFactory) -> httpx2.MockTransport:
    return httpx2.MockTransport(lambda _: httpx2.Response(200, json=tokens.jwks))


def runtime() -> KernelRuntime:
    engine = create_async_engine("postgresql+asyncpg://")
    return KernelRuntime(
        engine, create_session_factory(engine), build_telemetry("brownfield", "none")
    )


def capture_wire(response: httpx2.Response) -> Wire:
    headers = {
        name: tuple(response.headers.get_list(name))
        for name in STABLE_HEADERS
        if name in response.headers
    }
    return Wire(response.status_code, response.content, headers)


@pytest.mark.parametrize("case", CASES)
def test_http_contract_matrix(tokens: TokenFactory, case: Case) -> None:
    headers = dict(case.headers)
    if case.auth != "absent":
        expires_in = -120 if case.auth == "expired" else 300
        token = (
            "synthetic.invalid.jwt"
            if case.auth == "invalid"
            else synthetic_token(tokens, expires_in=expires_in)
        )
        headers.update({"authorization": f"Bearer {token}", "cookie": COOKIE})
    baseline = create_app(JWT_SETTINGS, jwks(tokens))
    candidate = create_app(JWT_SETTINGS, jwks(tokens), kernel=runtime())

    for app in (baseline, candidate):
        with TestClient(app) as client:
            response = client.request(case.method, case.path, headers=headers, content=case.body)
            assert capture_wire(response) == case.expected
            assert response.headers["content-length"] == str(len(case.expected.body))
            trace_id = response.headers["x-trace-id"]
            assert len(trace_id) == 32
            assert int(trace_id, 16) > 0


def test_wire_capture_distinguishes_repeated_vary_lines() -> None:
    async def vary_response(request: Request) -> Response:
        if request.path_params["representation"] == "repeated":
            response = Response(headers={"Vary": "Accept-Encoding"})
            response.headers.append("Vary", "X-Legacy")
            return response
        return Response(headers={"Vary": "Accept-Encoding, X-Legacy"})

    app = Starlette(routes=[Route("/vary/{representation}", vary_response)])
    with TestClient(app) as client:
        assert capture_wire(client.get("/vary/repeated")) == Wire(
            200, b"", {"vary": ("Accept-Encoding", "X-Legacy")}
        )
        assert capture_wire(client.get("/vary/combined")) == Wire(
            200, b"", {"vary": ("Accept-Encoding, X-Legacy",)}
        )


def object_at(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


def component_refs(value: JsonValue) -> Iterator[str]:
    if isinstance(value, dict):
        if "$ref" in value:
            reference = value["$ref"]
            assert isinstance(reference, str)
            yield reference
        for child in value.values():
            yield from component_refs(child)
    elif isinstance(value, list):
        for child in value:
            yield from component_refs(child)


@dataclass(frozen=True)
class SchemaContract:
    operation_id: str
    operation: dict[str, JsonValue]
    components: dict[str, JsonValue]


def schema_contract(response: httpx2.Response, path: str, method: str) -> SchemaContract:
    assert response.status_code == 200
    schema = object_at(TypeAdapter[JsonValue](JsonValue).validate_json(response.content))
    operation = object_at(object_at(object_at(schema["paths"])[path])[method.lower()])
    operation_id = operation.pop("operationId")
    assert isinstance(operation_id, str)
    components = object_at(schema["components"])
    reachable: dict[str, JsonValue] = {}
    pending = list(component_refs(operation))
    while pending:
        reference = pending.pop()
        if reference in reachable:
            continue
        parts = reference.split("/")
        assert len(parts) == 4, reference
        assert parts[:2] == ["#", "components"], reference
        _, _, section, component = parts
        target = object_at(components[section])[component]
        reachable[reference] = target
        pending.extend(component_refs(target))
    return SchemaContract(operation_id, operation, reachable)


@pytest.mark.parametrize(
    "drift",
    [
        "none",
        "other-method",
        "operation-id",
        "inline-schema",
        "nested-schema",
        "both-schema",
        "renderer",
    ],
)
def test_schema_and_renderer_drift_are_independent(tokens: TokenFactory, drift: str) -> None:
    async def changed_error(_: Request, error: Exception) -> JSONResponse:
        assert isinstance(error, RequestValidationError)
        return JSONResponse({"code": "different.renderer"}, status_code=422)

    baseline = create_app(JWT_SETTINGS, jwks(tokens))
    candidate = create_app(JWT_SETTINGS, jwks(tokens), kernel=runtime())
    if drift == "other-method":
        candidate.openapi()["paths"][ROUTE]["put"]["operationId"] = "changedAttachment"
        candidate.openapi()["components"]["schemas"]["Unused"] = {"type": "string"}
    elif drift == "operation-id":
        candidate.openapi()["paths"][ROUTE]["post"]["operationId"] = "changedSave"
    elif drift == "inline-schema":
        candidate.openapi()["paths"][ROUTE]["post"]["parameters"][0]["schema"]["minLength"] = 1
    elif drift in {"nested-schema", "both-schema"}:
        changed_apps = (baseline, candidate) if drift == "both-schema" else (candidate,)
        for app in changed_apps:
            name = app.openapi()["components"]["schemas"]["RecordData"]["properties"]["name"]
            name["maxLength"] = 40
    elif drift == "renderer":
        candidate.add_exception_handler(RequestValidationError, changed_error)

    pinned_schema = TypeAdapter(SchemaContract).validate_json(
        Path(__file__).with_name("post-openapi-contract.json").read_bytes()
    )
    headers = {"authorization": f"Bearer {synthetic_token(tokens)}", **JSON}
    with TestClient(baseline) as before, TestClient(candidate) as after:
        baseline_schema = schema_contract(before.get("/openapi.json"), ROUTE, "POST")
        candidate_schema = schema_contract(after.get("/openapi.json"), ROUTE, "POST")
        expected_wire = capture_wire(before.post(URL, content=b"{", headers=headers))
        candidate_wire = capture_wire(after.post(URL, content=b"{", headers=headers))

    assert (baseline_schema == pinned_schema) is (drift != "both-schema")
    assert pinned_schema.operation_id == "saveRecord"
    assert set(pinned_schema.components) == {
        f"#/components/schemas/{name}"
        for name in ("RecordInput", "RecordData", "RecordReceipt", "Rejection")
    }
    assert expected_wire == json_wire(422, MALFORMED)
    assert (candidate_schema.operation_id == pinned_schema.operation_id) is (
        drift != "operation-id"
    )
    assert (candidate_schema.operation == pinned_schema.operation) is (drift != "inline-schema")
    assert (candidate_schema.components == pinned_schema.components) is (
        drift not in {"nested-schema", "both-schema"}
    )
    assert (candidate_wire == expected_wire) is (drift != "renderer")


class SyntheticLockDriverError(Exception):
    sqlstate = "55P03"


@pytest.mark.parametrize("fault", ["none", "operation", "commit"])
def test_execute_translates_operation_errors_and_leaves_commit_errors_to_the_service(
    tokens: TokenFactory, caplog: pytest.LogCaptureFixture, fault: str
) -> None:
    steps: list[str] = []
    trace_ids: list[str | None] = []

    def lock_failure() -> DBAPIError:
        return DBAPIError(None, None, SyntheticLockDriverError("synthetic SQL diagnostics"))

    class ObservedSession(AsyncSession):
        async def commit(self) -> None:
            steps.append("commit")
            if fault == "commit":
                raise lock_failure()
            await super().commit()

        async def rollback(self) -> None:
            steps.append("rollback")
            await super().rollback()

        async def close(self) -> None:
            steps.append("close")
            await super().close()

    async def operation(record_id: str, body: RecordInput) -> RecordReceipt:
        steps.append("operation")
        assert current_principal().user == current_user()
        assert current_user().id == USER_ID
        assert current_principal().organization_id == current_organization_id() == ORGANIZATION_ID
        assert isinstance(current_session_provider().session, ObservedSession)
        trace_ids.append(current_trace_id())
        if fault == "operation":
            raise lock_failure()
        return await save_record(record_id, body)

    engine = create_async_engine("postgresql+asyncpg://")
    kernel = KernelRuntime(
        engine,
        async_sessionmaker(engine, class_=ObservedSession),
        build_telemetry("brownfield", "none"),
    )
    app = create_app(JWT_SETTINGS, jwks(tokens), kernel=kernel, save=operation)

    async def observe(scope: Scope, receive: Receive, send: Send) -> None:
        async def observe_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                steps.append("response")
            await send(message)

        await app(scope, receive, observe_send)

    with TestClient(observe) as client:
        response = client.post(
            URL,
            content=VALID_JSON,
            headers={"authorization": f"Bearer {synthetic_token(tokens)}", **JSON},
        )

    assert trace_ids == [response.headers["x-trace-id"]]
    failures = [
        getattr(record, "failure_type", None)
        for record in caplog.records
        if record.getMessage() == "record write failed"
    ]
    if fault == "none":
        assert failures == []
        assert capture_wire(response) == json_wire(200, RECEIPT)
        assert steps == ["operation", "commit", "close", "response"]
    else:
        assert capture_wire(response) == json_wire(500, b'{"code":"server.internal_error"}')
        if fault == "operation":
            assert failures == ["LockConflict"]
            assert steps == ["operation", "rollback", "close", "response"]
        else:
            assert failures == ["DBAPIError"]
            assert steps == ["operation", "commit", "rollback", "close", "response"]


def test_audit_keeps_current_route_status_and_trace_without_credentials(
    tokens: TokenFactory, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel = runtime()
    exporter = InMemorySpanExporter()
    kernel.telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setenv("OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_SERVER_REQUEST", ".*")
    accepted, expired = synthetic_token(tokens), synthetic_token(tokens, expires_in=-120)
    buffer = StringIO()
    output = logging.StreamHandler(buffer)
    output.setFormatter(JsonFormatter())
    app_logger = logging.getLogger("brownfield_http_policy")
    app_logger.addHandler(output)
    unknown_route = "/synthetic-unmatched"
    try:
        app = create_app(JWT_SETTINGS, jwks(tokens), kernel=kernel)
        with caplog.at_level(logging.INFO, logger=app_logger.name), TestClient(app) as client:
            responses = [
                client.post(
                    path,
                    content=VALID_JSON,
                    headers={"authorization": f"Bearer {token}", "cookie": COOKIE, **JSON},
                )
                for path, token in ((URL, accepted), (URL, expired), (unknown_route, expired))
            ]
            spans: tuple[ReadableSpan, ...] = exporter.get_finished_spans()
    finally:
        app_logger.removeHandler(output)
        output.close()

    serialized = buffer.getvalue()
    records = [json.loads(line) for line in serialized.splitlines()]
    assert len(records) == 3
    assert [response.status_code for response in responses] == [200, 401, 404]
    for record, response, route in zip(records, responses, (ROUTE, ROUTE, None), strict=True):
        assert record["method"] == "POST"
        assert record["route"] == route
        assert record["status"] == response.status_code
        assert record["trace_id"] == response.headers["x-trace-id"]
        assert set(record) == {
            "timestamp",
            "level",
            "logger",
            "message",
            "trace_id",
            "method",
            "route",
            "status",
        }
    server_spans = [span for span in spans if span.kind is SpanKind.SERVER]
    assert len(server_spans) == 3
    assert {
        f"{span.context.trace_id:032x}" for span in server_spans if span.context is not None
    } == {record["trace_id"] for record in records}
    span_attributes = str([span.attributes for span in server_spans])
    for marker in (accepted, expired, COOKIE, "synthetic-cookie-value", USER_ID, "Bearer "):
        assert marker not in serialized
        assert marker not in span_attributes
    assert unknown_route not in serialized


def test_lifespan_releases_jwks_then_engine_then_telemetry(
    tokens: TokenFactory,
) -> None:
    closed: list[str] = []
    kernel = runtime()

    class ObservedTransport(httpx2.MockTransport):
        async def aclose(self) -> None:
            closed.append("jwks")
            await super().aclose()

    class ObservedExporter(InMemorySpanExporter):
        def shutdown(self) -> None:
            closed.append("telemetry")
            super().shutdown()

    def engine_disposed(_: Engine) -> None:
        closed.append("engine")

    event.listen(kernel.engine.sync_engine, "engine_disposed", engine_disposed)
    kernel.telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(ObservedExporter()))
    transport = ObservedTransport(lambda _: httpx2.Response(200, json=tokens.jwks))
    with TestClient(create_app(JWT_SETTINGS, transport, kernel=kernel)) as client:
        response = client.post(
            URL,
            content=VALID_JSON,
            headers={"authorization": f"Bearer {synthetic_token(tokens)}", **JSON},
        )
        assert response.status_code == 200
        assert closed == []

    assert closed == ["jwks", "engine", "telemetry"]
