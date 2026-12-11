from pathlib import Path
from typing import cast

import pytest
from httpx2 import ASGITransport, AsyncClient, Response
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from sqlalchemy import text

from .cache import AdoptedCache
from .conftest import CacheExercise, redis_command
from .http import make_app
from .read_through import Hit, JsonValue, Lookup, Unavailable
from .reports import ReportController, ReportRepository, legacy_update_and_invalidate

SUMMARY = "/tenants/alpha/reports/summary"
SUMMARY_KEY = "legacy:report:alpha:summary"
ALPHA_AUTH = {"Authorization": "Bearer alpha-token"}
BETA_AUTH = {"Authorization": "Bearer beta-token"}

_SAMPLE_VALUES: tuple[tuple[JsonValue, bytes, bytes], ...] = (
    (None, b"null", b"null"),
    (False, b"false", b"false"),
    (0, b"0", b"0"),
    ("", b'""', b'""'),
    ("café", b'"caf\\u00e9"', '"café"'.encode()),
    (
        {"map_key": [True, None, 2.5]},
        b'{"map_key":[true,null,2.5]}',
        b'{"map_key":[true,null,2.5]}',
    ),
)


async def _redis_time_ms(exercise: CacheExercise) -> int:
    seconds, microseconds = cast(tuple[int, int], await redis_command(exercise.redis, "TIME"))
    return seconds * 1000 + microseconds // 1000


def _assert_problem(response: Response, status: int, code: str, title: str) -> None:
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert (body["type"], body["status"], body["code"], body["title"]) == (
        f"/problems/{code}",
        status,
        code,
        title,
    )


async def test_legacy_invalidation_observes_committed_data(
    exercise: CacheExercise, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = exercise.legacy_cache.client
    await exercise.legacy_cache.fill(SUMMARY_KEY, None)
    observed_payloads: list[object] = []
    query = text("SELECT payload FROM reports WHERE tenant = 'alpha' AND report_id = 'summary'")

    async with exercise.engine.connect() as observer:
        assert await observer.scalar(query) == "null"

        async def observed_delete(key: str) -> object:
            observed_payloads.append(await observer.scalar(query))
            return await redis_command(client, "DEL", key)

        monkeypatch.setattr(client, "delete", observed_delete)
        await legacy_update_and_invalidate(exercise.engine, client, "alpha", "summary", "updated")

    assert observed_payloads == ['"updated"']
    assert await exercise.redis.get(SUMMARY_KEY) is None


@pytest.mark.parametrize("writer_order", [("v1", "v2"), ("v2", "v1")], ids=["v1-first", "v2-first"])
async def test_alternating_releases_preserve_the_legacy_contract(
    exercise: CacheExercise, writer_order: tuple[str, str]
) -> None:
    clients = {"v1": exercise.legacy, "v2": exercise.adopted}
    for step, (value, raw, body) in enumerate(_SAMPLE_VALUES):
        if step > 0:
            async with exercise.observe(f"v1 invalidation {step}", commands={"del": 1}, writes=1):
                await legacy_update_and_invalidate(
                    exercise.engine, exercise.legacy_cache.client, "alpha", "summary", value
                )
            assert await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY) == -2

        writer_name = writer_order[step % 2]
        reader_name = writer_order[1 - step % 2]
        before = await _redis_time_ms(exercise)
        async with exercise.observe(
            f"{writer_name} cold write {step}", commands={"get": 1, "set": 1}, origin=1
        ):
            cold = await clients[writer_name].get(SUMMARY, headers=ALPHA_AUTH)
        after = await _redis_time_ms(exercise)
        assert (cold.status_code, cold.headers["content-type"], cold.content) == (
            200,
            "application/json",
            body,
        )
        assert await exercise.redis.get(SUMMARY_KEY) == raw
        deadline = await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY)
        assert isinstance(deadline, int)
        assert before + 120_000 <= deadline <= after + 120_000

        async with exercise.observe(
            f"{reader_name} cross-version warm read {step}", commands={"get": 1}
        ):
            warm = await clients[reader_name].get(SUMMARY, headers=ALPHA_AUTH)
        assert (warm.status_code, warm.headers["content-type"], warm.content) == (
            200,
            "application/json",
            body,
        )
        assert await exercise.redis.get(SUMMARY_KEY) == raw
        assert await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY) == deadline

    if writer_order[-1] == "v2":
        async with exercise.observe("v1 rollback read", commands={"get": 1}):
            rolled_back = await exercise.legacy.get(SUMMARY, headers=ALPHA_AUTH)
        assert (rolled_back.status_code, rolled_back.content) == (200, _SAMPLE_VALUES[-1][2])


async def test_tenant_isolation_precedes_cache_lookup(exercise: CacheExercise) -> None:
    for client, label in ((exercise.legacy, "v1"), (exercise.adopted, "v2")):
        async with exercise.observe(f"{label} missing credentials", commands={}):
            unauthenticated = await client.get(SUMMARY)
        _assert_problem(unauthenticated, 401, "auth.unauthenticated", "Authentication required")
        assert unauthenticated.headers["www-authenticate"] == "Bearer"

        async with exercise.observe(f"{label} invalid tenant path", commands={}):
            invalid = await client.get("/tenants/INVALID/reports/summary", headers=ALPHA_AUTH)
        _assert_problem(invalid, 422, "validation.failed", "Validation failed")
        assert invalid.json()["errors"][0]["parameter"] == "tenant"

        async with exercise.observe(
            f"{label} alpha warmup", commands={"get": 1, "set": 1}, origin=1
        ):
            alpha = await client.get(SUMMARY, headers=ALPHA_AUTH)
        assert (alpha.status_code, alpha.content) == (200, b"null")

        async with exercise.observe(f"{label} mismatched tenant", commands={}):
            cross_tenant = await client.get(SUMMARY, headers=BETA_AUTH)
        _assert_problem(cross_tenant, 404, "reports.not_found", "Report not found")

        async with exercise.observe(
            f"{label} same id under beta", commands={"get": 1, "set": 1}, origin=1
        ):
            beta = await client.get("/tenants/beta/reports/summary", headers=BETA_AUTH)
        assert (beta.status_code, beta.content) == (200, b"99")
        assert await exercise.redis.get(SUMMARY_KEY) == b"null"
        assert await exercise.redis.get("legacy:report:beta:summary") == b"99"
        await redis_command(exercise.redis, "DEL", SUMMARY_KEY, "legacy:report:beta:summary")


async def test_current_scope_is_checked_before_cache(exercise: CacheExercise) -> None:
    url = "/tenants/alpha/reports/restricted"
    key = "legacy:report:alpha:restricted"
    async with exercise.observe(
        "restricted v1 cold", commands={"get": 1, "set": 1}, scope=1, origin=1
    ):
        legacy = await exercise.legacy.get(url, headers=ALPHA_AUTH)
    assert (legacy.status_code, legacy.content) == (200, b"42")

    async with exercise.observe("restricted v2 warm", commands={"get": 1}, scope=1):
        adopted = await exercise.adopted.get(url, headers=ALPHA_AUTH)
    assert (adopted.status_code, adopted.content) == (200, b"42")

    async with exercise.engine.begin() as connection:
        await connection.execute(text("DELETE FROM report_grants WHERE tenant = 'alpha'"))

    for client, label in ((exercise.legacy, "v1"), (exercise.adopted, "v2")):
        async with exercise.observe(f"restricted {label} revoked", commands={}, scope=1):
            revoked = await client.get(url, headers=ALPHA_AUTH)
        assert revoked.status_code == 404
    assert await exercise.redis.get(key) == b"42"


@pytest.mark.parametrize(
    ("raw", "lookup"),
    [
        pytest.param(b"broken-json", Unavailable.UNSUPPORTED, id="invalid-json"),
        pytest.param(b'"\xff"', Unavailable.UNSUPPORTED, id="invalid-utf8"),
        pytest.param(b"1e999", Unavailable.UNSUPPORTED, id="non-finite-number"),
        pytest.param(b'"' + b"a" * 4096 + b'"', Unavailable.UNSUPPORTED, id="oversized"),
        pytest.param(b"[" * 17 + b"0" + b"]" * 17, Unavailable.UNSUPPORTED, id="nested"),
        pytest.param(b'"\\ud800"', Hit("\ud800"), id="actual-http-encoder-rejects-surrogate"),
    ],
)
async def test_invalid_cache_value_falls_back_without_repair(
    exercise: CacheExercise, raw: bytes, lookup: Lookup
) -> None:
    await exercise.redis.set(SUMMARY_KEY, raw, ex=45)
    deadline = await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY)
    assert await exercise.adopted_cache.read(SUMMARY_KEY) == lookup

    async with exercise.observe("invalid value fallback", commands={"get": 1}, origin=1):
        response = await exercise.adopted.get(SUMMARY, headers=ALPHA_AUTH)
    assert (response.status_code, response.content) == (200, b"null")
    assert await exercise.redis.get(SUMMARY_KEY) == raw
    assert await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY) == deadline


async def test_redis_command_failure_falls_back_without_write(exercise: CacheExercise) -> None:
    await redis_command(exercise.redis, "RPUSH", SUMMARY_KEY, "legacy-list")
    assert await exercise.adopted_cache.read(SUMMARY_KEY) is Unavailable.REDIS_ERROR
    async with exercise.observe("Redis WRONGTYPE fallback", commands={"get": 1}, origin=1):
        response = await exercise.adopted.get(SUMMARY, headers=ALPHA_AUTH)
    assert (response.status_code, response.content) == (200, b"null")
    assert await redis_command(exercise.redis, "LRANGE", SUMMARY_KEY, 0, -1) == [b"legacy-list"]


async def test_redis_connection_failure_keeps_current_scope(
    exercise: CacheExercise, tmp_path: Path
) -> None:
    socket_path = tmp_path / "unavailable.sock"
    async with Redis(
        unix_socket_path=str(socket_path),
        socket_connect_timeout=1,
        socket_timeout=1,
        retry=Retry(NoBackoff(), 0),
    ) as unavailable:
        cache = AdoptedCache(unavailable)
        assert await cache.read(SUMMARY_KEY) is Unavailable.REDIS_ERROR
        controller = ReportController(ReportRepository(exercise.engine), cache)
        async with AsyncClient(
            transport=ASGITransport(app=make_app(controller)), base_url="http://test"
        ) as client:
            async with exercise.observe("Redis connection failure", commands={}, scope=1, origin=1):
                response = await client.get("/tenants/alpha/reports/restricted", headers=ALPHA_AUTH)
            assert (response.status_code, response.content) == (200, b"42")


async def test_unencodable_source_is_not_cached(exercise: CacheExercise) -> None:
    async with exercise.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE reports SET payload = :payload"
                " WHERE tenant = 'alpha' AND report_id = 'summary'"
            ),
            {"payload": '"\\ud800"'},
        )

    async with exercise.observe("unencodable origin", commands={"get": 1}, origin=1):
        response = await exercise.adopted.get(SUMMARY, headers=ALPHA_AUTH)
    _assert_problem(response, 500, "server.internal_error", "Internal server error")
    assert await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY) == -2


async def test_unexpected_source_failure_returns_problem(
    exercise: CacheExercise, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unavailable(
        _repository: ReportRepository, _tenant: str, _report_id: str
    ) -> JsonValue:
        raise RuntimeError("internal source failure")

    monkeypatch.setattr(ReportRepository, "load", unavailable)
    controller = ReportController(ReportRepository(exercise.engine), exercise.adopted_cache)
    transport = ASGITransport(app=make_app(controller), raise_app_exceptions=False)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as client,
        exercise.observe("unexpected origin failure", commands={"get": 1}),
    ):
        response = await client.get(SUMMARY, headers=ALPHA_AUTH)
    _assert_problem(response, 500, "server.internal_error", "Internal server error")
    assert b"internal source failure" not in response.content


async def test_oversized_source_is_served_without_cache_fill(exercise: CacheExercise) -> None:
    value = "a" * 4096
    await legacy_update_and_invalidate(
        exercise.engine, exercise.legacy_cache.client, "alpha", "summary", value
    )
    async with exercise.observe("oversized origin", commands={"get": 1}, origin=1):
        response = await exercise.adopted.get(SUMMARY, headers=ALPHA_AUTH)
    assert (response.status_code, response.json()) == (200, value)
    assert await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY) == -2


async def test_miss_fill_cannot_overwrite_peer(exercise: CacheExercise) -> None:
    assert await exercise.adopted_cache.read(SUMMARY_KEY) is Unavailable.MISS
    await exercise.legacy_cache.fill(SUMMARY_KEY, "peer")
    deadline = await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY)

    async with exercise.observe("late fill", commands={"set": 1}):
        await exercise.adopted_cache.fill(SUMMARY_KEY, "late")
    assert await exercise.redis.get(SUMMARY_KEY) == b'"peer"'
    assert await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY) == deadline


async def test_fill_failure_returns_rendered_origin(exercise: CacheExercise) -> None:
    await redis_command(exercise.redis, "CONFIG", "SET", "maxmemory", 1)
    try:
        async with exercise.observe("Redis rejects fill", commands={"get": 1, "set": 1}, origin=1):
            response = await exercise.adopted.get(SUMMARY, headers=ALPHA_AUTH)
        assert (response.status_code, response.content) == (200, b"null")
        assert await redis_command(exercise.redis, "PEXPIRETIME", SUMMARY_KEY) == -2
    finally:
        await redis_command(exercise.redis, "CONFIG", "SET", "maxmemory", 0)
