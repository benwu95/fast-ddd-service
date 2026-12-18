import asyncio
import json
from base64 import b64encode
from collections.abc import AsyncGenerator
from functools import partial
from hashlib import sha256
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx2
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse, Response
from opentelemetry.trace import SpanKind
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fast_ddd_adapter.orm import DomainEventModel
from fast_ddd_port.auth import JwtVerifier
from fast_ddd_port.http import install_kernel
from fast_ddd_port.middleware import UnitOfWorkMiddleware
from fast_ddd_port.problem_asgi import ProblemResponseSender, serve_problem_http
from fast_ddd_port.problems import HttpProblem, kernel_problem, problem_json, problem_response
from fast_ddd_port.settings import KernelSettings
from fast_ddd_port.testing import TokenFactory
from tests.port.app_under_test import FRONTEND, JWT_SETTINGS, build_app
from tests.telemetry import Telemetry


@pytest.fixture(scope="session")
def tokens() -> TokenFactory:
    return TokenFactory(JWT_SETTINGS)


@pytest.fixture
async def client(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    tokens: TokenFactory,
) -> AsyncGenerator[httpx2.AsyncClient]:
    app = build_app(engine, session_factory, tokens)
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


def auth(
    tokens: TokenFactory,
    org: UUID,
    *,
    permissions: str = "order:create order:read order:void",
    expires_in: int = 300,
) -> dict[str, str]:
    return tokens.authorization(
        organization_id=org, permissions=permissions.split(), expires_in=expires_in
    )


async def create_order(
    client: httpx2.AsyncClient, tokens: TokenFactory, org: UUID, **body: Any
) -> httpx2.Response:
    response = await client.post(
        "/orders", json={"code": "c-" + uuid4().hex[:6], **body}, headers=auth(tokens, org)
    )
    assert response.status_code == 201, response.text
    return response


async def test_authentication_failures_are_401_with_challenge(
    client: httpx2.AsyncClient, tokens: TokenFactory, organization_id: UUID
) -> None:
    missing = await client.get(f"/orders/{uuid4()}")
    assert missing.status_code == 401
    assert missing.headers["WWW-Authenticate"] == "Bearer"
    assert missing.json()["code"] == "auth.unauthenticated"

    invalid = await client.get(f"/orders/{uuid4()}", headers={"Authorization": "Bearer x.y.z"})
    assert invalid.status_code == 401
    assert invalid.json()["code"] == "auth.token_invalid"
    assert 'error="invalid_token"' in invalid.headers["WWW-Authenticate"]

    expired = await client.get(
        f"/orders/{uuid4()}", headers=auth(tokens, organization_id, expires_in=-120)
    )
    assert expired.json()["code"] == "auth.token_expired"


async def test_jwks_unavailable_stays_internal_error_during_backoff(tokens: TokenFactory) -> None:
    requests: list[httpx2.Request] = []

    def unavailable(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(503)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(unavailable)) as client:
        app = UnitOfWorkMiddleware(
            FastAPI(),
            verifier=JwtVerifier(JWT_SETTINGS, client),
            session_factory=Mock(),
            public_paths=[],
        )
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://test"
        ) as http:
            for _ in range(2):
                response = await http.get("/orders", headers=auth(tokens, uuid4()))
                assert response.status_code == 500
                assert response.json()["code"] == "server.internal_error"
    assert len(requests) == 1


async def test_missing_permission_is_403(
    client: httpx2.AsyncClient, tokens: TokenFactory, organization_id: UUID
) -> None:
    response = await client.get(
        f"/orders/{uuid4()}", headers=auth(tokens, organization_id, permissions="order:create")
    )
    assert response.status_code == 403
    assert response.json()["code"] == "auth.permission_denied"


async def test_create_returns_resource_location_and_etag(
    client: httpx2.AsyncClient, tokens: TokenFactory, organization_id: UUID
) -> None:
    order_id = uuid4()
    response = await create_order(client, tokens, organization_id, id=str(order_id))

    body = response.json()
    assert response.headers["Location"] == f"/orders/{order_id}"
    assert response.headers["ETag"] == '"1"'
    assert body["etag"] == '"1"'
    assert body["createdAt"].endswith("Z")
    assert "created_at" not in body
    assert response.headers["X-Trace-Id"]

    duplicate = await client.post(
        "/orders",
        json={"id": str(order_id), "code": "again"},
        headers=auth(tokens, organization_id),
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "kernel_test.order.already_exists"


async def test_not_found_and_route_not_found(
    client: httpx2.AsyncClient, tokens: TokenFactory, organization_id: UUID
) -> None:
    created = await create_order(client, tokens, organization_id)
    other_org = await client.get(f"/orders/{created.json()['id']}", headers=auth(tokens, uuid4()))
    assert other_org.status_code == 404
    assert other_org.json()["code"] == "kernel_test.order.not_found"

    malformed = await client.get("/orders/not-a-uuid", headers=auth(tokens, organization_id))
    assert malformed.status_code == 404
    assert malformed.json()["code"] == "request.route_not_found"


async def test_preconditions_on_domain_command(
    client: httpx2.AsyncClient, tokens: TokenFactory, organization_id: UUID
) -> None:
    created = await create_order(client, tokens, organization_id)
    url = f"/orders/{created.json()['id']}/void"
    headers = auth(tokens, organization_id)

    missing = await client.post(url, json={"reason": "r"}, headers=headers)
    assert (missing.status_code, missing.json()["code"]) == (
        428,
        "concurrency.precondition_required",
    )
    star = await client.post(url, json={"reason": "r"}, headers={**headers, "If-Match": "*"})
    assert (star.status_code, star.json()["code"]) == (400, "concurrency.invalid_if_match")
    weak = await client.post(url, json={"reason": "r"}, headers={**headers, "If-Match": 'W/"1"'})
    assert weak.status_code == 400
    stale = await client.post(url, json={"reason": "r"}, headers={**headers, "If-Match": '"9"'})
    assert (stale.status_code, stale.json()["code"]) == (412, "concurrency.etag_mismatch")

    voided = await client.post(url, json={"reason": "r"}, headers={**headers, "If-Match": '"1"'})
    assert voided.status_code == 200
    assert voided.headers["ETag"] == '"2"'

    again = await client.post(url, json={"reason": "r"}, headers={**headers, "If-Match": '"2"'})
    assert again.status_code == 409
    problem = again.json()
    assert problem["code"] == "kernel_test.order.already_voided"
    assert problem["params"] == {"orderId": created.json()["id"]}
    assert problem["title"] == "Order already voided"
    assert again.headers["content-type"] == "application/problem+json"

    unknown = await client.post(
        f"/orders/{uuid4()}/void", json={"reason": "r"}, headers={**headers, "If-Match": '"1"'}
    )
    assert unknown.status_code == 404


async def test_request_shape_errors(
    client: httpx2.AsyncClient, tokens: TokenFactory, organization_id: UUID
) -> None:
    headers = auth(tokens, organization_id)

    malformed = await client.post(
        "/orders",
        content=b"{not json",
        headers={
            **auth(tokens, organization_id, permissions=""),
            "Content-Type": "application/json",
        },
    )
    assert (malformed.status_code, malformed.json()["code"]) == (400, "request.malformed_json")

    plain = await client.post(
        "/orders", content=b"code=x", headers={**headers, "Content-Type": "text/plain"}
    )
    assert (plain.status_code, plain.json()["code"]) == (415, "request.unsupported_media_type")

    invalid = await client.post(
        "/orders", json={"code": "x" * 60, "created_by": "me"}, headers=headers
    )
    assert invalid.status_code == 422
    errors = {e["code"]: e for e in invalid.json()["errors"]}
    assert errors["validation.string_too_long"]["pointer"] == "#/code"
    assert errors["validation.string_too_long"]["params"] == {"maxLength": 50}
    assert errors["validation.extra_forbidden"]["pointer"] == "#/created_by"


async def test_batch_returns_207_with_per_item_results(
    client: httpx2.AsyncClient, tokens: TokenFactory, organization_id: UUID
) -> None:
    headers = auth(tokens, organization_id)
    first = (await create_order(client, tokens, organization_id)).json()
    second = (await create_order(client, tokens, organization_id)).json()
    items = [
        {"id": first["id"], "etag": first["etag"], "reason": "r"},
        {"id": second["id"], "etag": '"7"', "reason": "r"},
        {"id": str(uuid4()), "etag": '"1"', "reason": "r"},
    ]

    response = await client.post("/orders/batch-void", json={"items": items}, headers=headers)

    assert response.status_code == 207
    results = response.json()["results"]
    assert [r["status"] for r in results] == [200, 412, 404]
    assert results[0]["data"]["status"] == "voided"
    assert results[1]["error"]["code"] == "concurrency.etag_mismatch"

    duplicated = await client.post(
        "/orders/batch-void", json={"items": [items[0], items[0]]}, headers=headers
    )
    assert duplicated.status_code == 422
    assert duplicated.json()["errors"] == [
        {
            "pointer": "#/items/1/id",
            "code": "validation.duplicate_id",
            "params": {},
            "detail": "The same id appears more than once in this batch",
        }
    ]


async def test_unexpected_error_is_500_with_cors_and_trace_id(
    client: httpx2.AsyncClient, tokens: TokenFactory, organization_id: UUID
) -> None:
    response = await client.get(
        "/orders/boom", headers={**auth(tokens, organization_id), "Origin": FRONTEND}
    )

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == FRONTEND
    assert response.json()["traceId"] == response.headers["X-Trace-Id"]
    assert "unexpected" not in response.text


async def test_cors_preflight_allows_write_methods(client: httpx2.AsyncClient) -> None:
    for method in ("POST", "PATCH", "DELETE"):
        response = await client.options(
            "/orders",
            headers={
                "Origin": FRONTEND,
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": "authorization,content-type,if-match",
            },
        )
        assert response.status_code == 200, method


async def test_openapi_marks_if_match_required_and_uses_readable_operation_ids(
    client: httpx2.AsyncClient,
) -> None:
    schema = (await client.get("/openapi.json")).json()
    void = schema["paths"]["/orders/{order_id}/void"]["post"]

    assert void["operationId"] == "voidOrder"
    if_match = next(p for p in void["parameters"] if p["name"] == "If-Match")
    assert if_match["required"] is True


@pytest.fixture
def problem_app(tokens: TokenFactory) -> FastAPI:
    app = FastAPI()
    install_kernel(
        app,
        settings=KernelSettings(
            service_name="kernel-tests",
            database_url="unused",
            jwt=JWT_SETTINGS,
            cors_allow_origins=[FRONTEND],
        ),
        verifier=tokens.verifier(),
        engine=cast(AsyncEngine, Mock(spec=AsyncEngine)),
        session_factory=async_sessionmaker[AsyncSession](),
    )
    return app


@pytest.mark.parametrize(
    ("status", "media", "body"),
    [
        (200, "text/plain", b"ok"),
        (404, "application/problem+json", b'{"title":"Missing","status":404}'),
        (404, "text/plain", b"missing"),
        (503, "text/plain", b"retry"),
        (412, "text/plain", b"stale"),
    ],
)
async def test_only_replaced_error_content_loses_its_etag(
    problem_app: FastAPI,
    tokens: TokenFactory,
    organization_id: UUID,
    status: int,
    media: str,
    body: bytes,
) -> None:
    tag = f'"{sha256(body).hexdigest()}"'

    @problem_app.get("/probe")
    @problem_app.head("/probe")
    async def probe() -> Response:
        return Response(body, status, {"ETag": tag, "Retry-After": "4"}, media)

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=problem_app),
        base_url="http://test",
        headers=auth(tokens, organization_id),
    ) as client:
        first = await client.get("/probe")
        second = await client.get("/probe")
        head = await client.head("/probe")

    replaced = status >= 400 and media == "text/plain"
    for response in (first, second, head):
        assert response.status_code == status
        assert response.headers["Retry-After"] == "4"
        assert response.headers.get("ETag") == (None if replaced else tag)
    assert head.content == b""
    if replaced:
        assert first.content != second.content
        assert first.json()["status"] == second.json()["status"] == status
        assert (
            first.headers["Content-Type"]
            == head.headers["Content-Type"]
            == "application/problem+json"
        )
    else:
        assert first.content == second.content == body


async def test_precondition_errors_keep_explicit_resource_versions(
    problem_app: FastAPI, tokens: TokenFactory, organization_id: UUID
) -> None:
    headers = {"ETag": '"7"'}

    @problem_app.get("/starlette")
    async def starlette_error() -> None:
        raise HTTPException(412, headers=headers)

    @problem_app.get("/kernel")
    async def kernel_error() -> None:
        raise HttpProblem("concurrency.etag_mismatch", headers=headers)

    @problem_app.get("/problem")
    async def explicit_problem() -> Response:
        return problem_response(kernel_problem("concurrency.etag_mismatch"), headers)

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=problem_app), base_url="http://test"
    ) as client:
        for path in ("/starlette", "/kernel", "/problem"):
            response = await client.get(path, headers=auth(tokens, organization_id))
            assert response.status_code == response.json()["status"] == 412
            assert response.headers["ETag"] == '"7"'


@pytest.mark.parametrize("method", ["GET", "HEAD"])
async def test_vendor_error_drops_etag_at_the_asgi_boundary(method: str) -> None:
    async def vendor(_: Scope, __: Receive, send: Send) -> None:
        headers = [(b"ETag", b'"7"'), (b"allow", b"GET"), (b"www-authenticate", b"Bearer")]
        await send({"type": "http.response.start", "status": 412, "headers": headers})
        await send({"type": "http.response.body", "body": b"stale"})

    async def receive() -> Message:
        return {"type": "http.disconnect"}

    frames: list[Message] = []

    async def send(message: Message) -> None:
        frames.append(message)

    await serve_problem_http(vendor, {"type": "http", "method": method}, receive, send)
    start, body = frames
    assert start["status"] == 412
    headers = dict(start["headers"])
    assert b"etag" not in headers
    assert headers[b"allow"] == b"GET"
    assert headers[b"www-authenticate"] == b"Bearer"
    if method == "HEAD":
        assert body["body"] == b""
    else:
        assert json.loads(body["body"])["status"] == 412


@pytest.mark.parametrize(
    ("status", "media"),
    [(503, b"text/plain"), (503, b"application/problem+json"), (200, b"text/plain")],
)
async def test_rewritten_errors_filter_trailer_declarations_and_frames(
    status: int, media: bytes
) -> None:
    frames: list[Message] = []

    async def send(message: Message) -> None:
        frames.append(message)

    sender = ProblemResponseSender({"type": "http", "method": "GET"}, send)
    headers = [
        (b"content-type", media),
        (b"trailer", b"ETag"),
        (b"trailer", b"Server-Timing, eTag, Content-Digest"),
    ]
    start: Message = {
        "type": "http.response.start",
        "status": status,
        "headers": headers,
        "trailers": True,
    }
    first: Message = {
        "type": "http.response.trailers",
        "headers": [(b"etag", b'"old"')],
        "more_trailers": True,
    }
    timing = (b"server-timing", b"db;dur=2")
    last: Message = {
        "type": "http.response.trailers",
        "headers": [timing, (b"content-digest", b"old")],
    }
    await sender({**start, "headers": iter(headers)})
    await sender({"type": "http.response.body", "body": b"{}"})
    await sender(first)
    await sender(last)

    if status == 503 and media == b"text/plain":
        assert frames[0]["trailers"] is True
        assert [v for k, v in frames[0]["headers"] if k == b"trailer"] == [b"Server-Timing"]
        assert frames[2:] == [{**first, "headers": []}, {**last, "headers": [timing]}]
    else:
        assert {**frames[0], "headers": list(frames[0]["headers"])} == start
        assert frames[2:] == [first, last]


async def test_explicit_http_errors_match_openapi_and_keep_protocol_headers(
    problem_app: FastAPI, tokens: TokenFactory, organization_id: UUID
) -> None:
    @problem_app.get("/limited", responses={429: {"description": "Rate limit reached"}})
    async def limited() -> None:
        raise HTTPException(429, "internal detail", headers={"Retry-After": "5"})

    @problem_app.get(
        "/direct", responses={418: {"description": "Direct error", "content": {"text/plain": {}}}}
    )
    async def direct() -> PlainTextResponse:
        response = PlainTextResponse("private body", status_code=418)
        response.headers.append("Set-Cookie", "a=1")
        response.headers.append("Set-Cookie", "b=2")
        response.headers["Content-Encoding"] = "gzip"
        old_digest = b64encode(sha256(response.body).digest()).decode("ascii")
        response.headers["Content-Digest"] = f"sha-256=:{old_digest}:"
        response.headers["Repr-Digest"] = f"sha-256=:{old_digest}:"
        response.headers["Digest"] = f"sha-256={old_digest}"
        response.headers["Content-MD5"] = "old-representation"
        return response

    headers = {**auth(tokens, organization_id), "Origin": FRONTEND}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=problem_app), base_url="http://test"
    ) as client:
        rate = await client.get("/limited", headers=headers)
        direct_error = await client.get("/direct", headers=headers)
        schema = (await client.get("/openapi.json")).json()

    for path, response, status, code, title in (
        ("/limited", rate, 429, "rate_limit.exceeded", "Too many requests"),
        ("/direct", direct_error, 418, "http.status_418", "I'm a Teapot"),
    ):
        assert response.status_code == status
        assert response.headers["Content-Type"] == "application/problem+json"
        assert response.json() == {
            "code": code,
            "params": {},
            "status": status,
            "title": title,
            "traceId": response.headers["X-Trace-Id"],
            "type": f"/problems/{code}",
        }
        assert response.headers["Access-Control-Allow-Origin"] == FRONTEND
        assert int(response.headers["Content-Length"]) == len(response.content)
        assert schema["paths"][path]["get"]["responses"][str(status)]["content"] == {
            "application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}
        }
    assert rate.headers["Retry-After"] == "5"
    assert schema["paths"]["/limited"]["get"]["responses"]["429"]["headers"]["Retry-After"] == {
        "schema": {"type": "string"}
    }
    assert direct_error.headers.get_list("Set-Cookie") == ["a=1", "b=2"]
    for old_header in (
        "Content-Encoding",
        "Content-Digest",
        "Repr-Digest",
        "Digest",
        "Content-MD5",
    ):
        assert old_header not in direct_error.headers


@pytest.mark.parametrize(
    ("overrides", "allowed_origin"),
    [
        ({"Origin": "https://denied.example"}, None),
        ({"Access-Control-Request-Method": "TRACE"}, FRONTEND),
        ({"Access-Control-Request-Headers": "x-denied"}, FRONTEND),
        ({"Access-Control-Request-Private-Network": "true"}, FRONTEND),
    ],
)
async def test_cors_preflight_rejection_keeps_policy_headers(
    problem_app: FastAPI, overrides: dict[str, str], allowed_origin: str | None
) -> None:
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=problem_app), base_url="http://test"
    ) as client:
        response = await client.options(
            "/health/live",
            headers={"Origin": FRONTEND, "Access-Control-Request-Method": "GET", **overrides},
        )
    assert response.status_code == 400
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.json() == {
        "type": "/problems/request.cors_rejected",
        "title": "CORS preflight rejected",
        "status": 400,
        "code": "request.cors_rejected",
        "params": {},
    }
    assert response.headers.get("Access-Control-Allow-Origin") == allowed_origin
    assert response.headers["Vary"].split(", ") == [
        "Origin",
        "Access-Control-Request-Method",
        "Access-Control-Request-Headers",
        "Access-Control-Request-Private-Network",
    ]


@pytest.mark.parametrize("use_uow", [True, False], ids=["uow", "vendor"])
async def test_late_error_keeps_the_initial_response(
    tokens: TokenFactory, caplog: pytest.LogCaptureFixture, use_uow: bool
) -> None:
    failure = HttpProblem("server.unavailable")
    status = 200 if use_uow else 400

    async def emit_then_fail(_: Scope, __: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b"first", "more_body": True})
        raise failure

    async def receive() -> Message:
        return {"type": "http.disconnect"}

    messages: list[Message] = []

    async def send(message: Message) -> None:
        messages.append(message)

    scope: Scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
    app: ASGIApp
    if use_uow:
        app = UnitOfWorkMiddleware(
            emit_then_fail,
            verifier=tokens.verifier(),
            session_factory=async_sessionmaker[AsyncSession](),
            public_paths=["/"],
        )
    else:
        app = partial(serve_problem_http, emit_then_fail)
    with pytest.raises(HttpProblem) as exc:
        await app(scope, receive, send)

    assert exc.value is failure
    assert messages[0]["type"] == "http.response.start"
    assert messages[0]["status"] == status
    assert messages[1:] == (
        [{"type": "http.response.body", "body": b"first", "more_body": True}] if use_uow else []
    )
    assert any(record.exc_info and record.exc_info[1] is failure for record in caplog.records)


async def test_health_endpoints_are_public(client: httpx2.AsyncClient) -> None:
    assert (await client.get("/health/live")).status_code == 200
    assert (await client.get("/health/ready")).json() == {"status": "ok"}


async def event_context(
    factory: async_sessionmaker[AsyncSession],
) -> dict[UUID | None, tuple[UUID | None, str | None]]:
    async with factory() as session:
        rows = await session.execute(
            select(
                DomainEventModel.aggregate_id,
                DomainEventModel.organization_id,
                DomainEventModel.trace_id,
            )
        )
        return {row[0]: (row[1], row[2]) for row in rows}


async def test_trace_id_is_the_server_spans_and_is_recorded_on_events(
    client: httpx2.AsyncClient,
    tokens: TokenFactory,
    organization_id: UUID,
    session_factory: async_sessionmaker[AsyncSession],
    telemetry: Telemetry,
) -> None:
    response = await create_order(client, tokens, organization_id)
    trace_id = response.headers["X-Trace-Id"]

    assert [span.kind for span in telemetry.spans(trace_id)].count(SpanKind.SERVER) == 1
    assert await event_context(session_factory) == {
        UUID(response.json()["id"]): (organization_id, trace_id)
    }

    order_path = response.headers["Location"]
    await client.get(order_path, headers=auth(tokens, organization_id))
    routes = {
        (attributes["http.method"], attributes.get("http.target"))
        for attributes, _ in telemetry.points("http.server.duration")
    }
    assert {("POST", "/orders"), ("GET", "/orders/{order_id}")} <= routes
    assert order_path not in {target for _, target in routes}


async def test_concurrent_requests_keep_their_own_context(
    client: httpx2.AsyncClient,
    tokens: TokenFactory,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organizations = [uuid4(), uuid4()]
    responses = await asyncio.gather(
        *(create_order(client, tokens, organizations[i % 2]) for i in range(10))
    )

    expected = {
        UUID(response.json()["id"]): (organizations[i % 2], response.headers["X-Trace-Id"])
        for i, response in enumerate(responses)
    }
    assert await event_context(session_factory) == expected
    assert len({trace_id for _, trace_id in expected.values()}) == 10


def test_problem_json_is_the_problem_response_body() -> None:
    problem = kernel_problem("auth.permission_denied", "missing permission invoice:void")
    body = problem_json(problem)
    assert body == {
        "type": "/problems/auth.permission_denied",
        "title": "Permission denied",
        "status": 403,
        "detail": "missing permission invoice:void",
        "code": "auth.permission_denied",
        "params": {},
    }
    assert problem_response(problem).body == problem_response(problem).render(body)
