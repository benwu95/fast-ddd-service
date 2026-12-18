import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from fast_ddd.context import User
from fast_ddd_adapter.http_client import create_http_client
from fast_ddd_port.auth import JwksCache, JwtVerifier, Principal, ensure_permission
from fast_ddd_port.problems import HttpProblem
from fast_ddd_port.settings import JwtSettings


@pytest.fixture
def settings() -> JwtSettings:
    return JwtSettings(
        issuer="https://issuer.test",
        audience="tests",
        jwks_url="https://issuer.test/keys",
        user_id_claim="sub",
        organization_id_claim="org",
        permissions_claim="scope",
        permissions_format="space_separated",
        leeway_seconds=0,
    )


class SigningKey:
    def __init__(self, kid: str) -> None:
        self.kid = kid
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public = {
            **RSAAlgorithm.to_jwk(self.private.public_key(), as_dict=True),
            "kid": kid,
            "alg": "RS256",
            "use": "sig",
        }

    def token(
        self,
        settings: JwtSettings,
        overrides: Mapping[str, Any] | None = None,
        *,
        algorithm: str = "RS256",
    ) -> str:
        claims = {
            "iss": settings.issuer,
            "aud": settings.audience,
            "exp": int(time.time()) + 300,
            "sub": "user-1",
            "org": str(uuid4()),
            "scope": "invoice:read invoice:void",
            **(overrides or {}),
        }
        return jwt.encode(claims, self.private, algorithm=algorithm, headers={"kid": self.kid})


@pytest.fixture
def key() -> SigningKey:
    return SigningKey("original")


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "wrong"},
        {"aud": "wrong"},
        {"nbf": int(time.time()) + 3600},
        {"exp": int(time.time()) - 3600},
        {"exp": None},
        {"nbf": None},
        {"iat": None},
        {"sub": 12},
        {"sub": " "},
        {"org": "bad"},
        {"org": ""},
        {"org": []},
        {"scope": ["invoice:read"]},
        {"scope": {"invoice:read": True}},
        {"scope": 1},
    ],
)
async def test_invalid_signed_claims_are_rejected(
    settings: JwtSettings,
    key: SigningKey,
    overrides: dict[str, Any],
) -> None:
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json={"keys": [key.public]}))
    ) as client:
        with pytest.raises(HttpProblem) as raised:
            await JwtVerifier(settings, client).verify(key.token(settings, overrides))
    assert raised.value.status == 401
    assert 'error="invalid_token"' in raised.value.headers["WWW-Authenticate"]


@pytest.mark.parametrize("algorithm", ["RS256", "RS512"])
async def test_signature_and_algorithm_allowlist_are_enforced(
    settings: JwtSettings,
    key: SigningKey,
    algorithm: str,
) -> None:
    other = SigningKey(key.kid)
    signer = other if algorithm == "RS256" else key
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json={"keys": [key.public]}))
    ) as client:
        with pytest.raises(HttpProblem, match=r"auth\.token_invalid"):
            await JwtVerifier(settings, client).verify(signer.token(settings, algorithm=algorithm))


@pytest.mark.parametrize("permissions", ["invoice:read", [1], ["invoice:read", None], [""], {}])
async def test_list_permissions_reject_wrong_shapes(
    settings: JwtSettings,
    key: SigningKey,
    permissions: Any,
) -> None:
    settings.permissions_format = "list"
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json={"keys": [key.public]}))
    ) as client:
        with pytest.raises(HttpProblem, match=r"auth\.token_invalid"):
            await JwtVerifier(settings, client).verify(key.token(settings, {"scope": permissions}))


@dataclass
class Clock:
    now: float = 0.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr("fast_ddd_port.auth.time", clock)
    return clock


async def test_jwks_cache_refreshes_for_rotation_and_expiration(
    settings: JwtSettings,
    key: SigningKey,
    clock: Clock,
) -> None:
    rotated = SigningKey("rotated")
    keys = [key.public]
    calls: list[str] = []

    def fetch(request: httpx2.Request) -> httpx2.Response:
        calls.append(str(request.url))
        return httpx2.Response(200, json={"keys": keys})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(fetch)) as client:
        verifier = JwtVerifier(settings, client)
        assert (await verifier.verify(key.token(settings))).permissions == {
            "invoice:read",
            "invoice:void",
        }
        await verifier.verify(key.token(settings))
        assert len(calls) == 1
        keys.append(rotated.public)
        clock.now = 4.999
        with pytest.raises(HttpProblem, match=r"auth\.token_invalid"):
            await verifier.verify(rotated.token(settings))
        assert len(calls) == 1
        clock.now = 5
        await verifier.verify(rotated.token(settings))
        assert len(calls) == 2
        clock.now += settings.jwks_cache_seconds
        await verifier.verify(rotated.token(settings))
        assert len(calls) == 2
        clock.now += 1
        keys.remove(key.public)
        await verifier.verify(rotated.token(settings))
        assert len(calls) == 3
        with pytest.raises(HttpProblem, match=r"auth\.token_invalid"):
            await verifier.verify(key.token(settings))
        clock.now += 5
        with pytest.raises(HttpProblem, match=r"auth\.token_invalid"):
            await verifier.verify(SigningKey("absent").token(settings))
        assert len(calls) == 4


@pytest.mark.parametrize(
    ("permissions_format", "permissions"),
    [
        ("list", ["invoice:read", "invoice:void"]),
        ("space_separated", "invoice:read invoice:void"),
    ],
)
async def test_configured_permission_shapes_and_global_identity(
    settings: JwtSettings,
    key: SigningKey,
    permissions_format: str,
    permissions: Any,
) -> None:
    settings = settings.model_copy(update={"permissions_format": permissions_format})
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json={"keys": [key.public]}))
    ) as client:
        principal = await JwtVerifier(settings, client).verify(
            key.token(settings, {"org": None, "scope": permissions})
        )
    assert principal.organization_id is None
    assert principal.permissions == {"invoice:read", "invoice:void"}


def test_ensure_permission_accepts_granted_and_rejects_missing_permission() -> None:
    principal = Principal(
        user=User(id="user-1", name=None),
        organization_id=uuid4(),
        permissions=frozenset({"invoice:read"}),
        claims={},
    )
    ensure_permission(principal, "invoice:read")
    with pytest.raises(HttpProblem) as raised:
        ensure_permission(principal, "invoice:void")
    assert raised.value.code == "auth.permission_denied"
    assert raised.value.detail == "missing permission invoice:void"


async def test_jwks_cache_revalidates_direct_construction(settings: JwtSettings) -> None:
    url = "http://issuer.test/keys?token=private-value"
    async with httpx2.AsyncClient() as client:
        with pytest.raises(ValueError, match="jwks_url") as error:
            JwksCache(url, client, 300)
        assert "private-value" not in str(error.value)
        with pytest.raises(ValueError, match="jwks_url"):
            JwtVerifier(settings.model_copy(update={"jwks_url": url}), client)


@pytest.mark.parametrize("scheme", ["http", "https"])
async def test_jwks_rejects_redirect_without_replacing_cached_keys(
    settings: JwtSettings, key: SigningKey, scheme: str, clock: Clock
) -> None:
    rotated = SigningKey("rotated")
    calls: list[str] = []
    url = "https://例子.test:8443/keys?name=@example"
    target = "https://xn--fsqu00a.test:8443/keys?name=@example"
    settings = JwtSettings.model_validate({**settings.model_dump(), "jwks_url": url})

    def fetch(request: httpx2.Request) -> httpx2.Response:
        calls.append(str(request.url))
        if len(calls) == 2:
            return httpx2.Response(302, headers={"Location": f"{scheme}://other.test/"})
        current = key if len(calls) == 1 else rotated
        return httpx2.Response(200, json={"keys": [current.public]})

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(fetch), follow_redirects=True
    ) as client:
        verifier = JwtVerifier(settings, client)
        await verifier.verify(key.token(settings))
        clock.now += 5
        with pytest.raises(httpx2.HTTPStatusError) as error:
            await verifier.verify(rotated.token(settings))
        assert error.value.response.status_code == 302
        await verifier.verify(key.token(settings))
        with pytest.raises(RuntimeError, match="JWKS"):
            await verifier.verify(rotated.token(settings))
        assert calls == [target, target]
        clock.now += 5
        await verifier.verify(rotated.token(settings))
        assert calls == [target, target, target]


class KeySource:
    def __init__(self, key: SigningKey) -> None:
        self.keys = [key.public]
        self.calls = 0
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def fetch(self, _: httpx2.Request) -> httpx2.Response:
        self.calls += 1
        self.started.set()
        await self.release.wait()
        return httpx2.Response(200, json={"keys": self.keys})


async def test_concurrent_verification_shares_only_the_download(
    settings: JwtSettings, key: SigningKey, clock: Clock
) -> None:
    source = KeySource(key)
    good = key.token(settings)
    bad = SigningKey(key.kid).token(settings)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(source.fetch)) as client:
        verifier = JwtVerifier(settings, client)
        for expected in (1, 2):
            source.started.clear()
            source.release.clear()
            jobs = [asyncio.create_task(verifier.verify(token)) for token in [good, bad] * 4]
            await asyncio.wait_for(source.started.wait(), 2)
            source.release.set()
            results = await asyncio.gather(*jobs, return_exceptions=True)
            assert source.calls == expected
            assert all(isinstance(r, Principal) for r in results[::2])
            assert all(isinstance(r, HttpProblem) and r.status == 401 for r in results[1::2])
            clock.now += settings.jwks_cache_seconds + 1


async def test_valid_hit_bypasses_inflight_refresh_and_instances_are_independent(
    settings: JwtSettings, key: SigningKey, clock: Clock
) -> None:
    source = KeySource(key)
    source.release.set()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(source.fetch)) as client:
        cache = JwksCache(settings.jwks_url, client, 300)
        assert await cache.key_for(key.kid)
        assert await JwksCache(settings.jwks_url, client, 300).key_for(key.kid)
        assert source.calls == 2
        clock.now = 5
        source.started.clear()
        source.release.clear()
        miss = asyncio.create_task(cache.key_for("unknown"))
        await asyncio.wait_for(source.started.wait(), 2)
        try:
            assert await asyncio.wait_for(cache.key_for(key.kid), 1)
        finally:
            source.release.set()
            await miss
        assert source.calls == 3


@pytest.mark.parametrize("ttl", [1, 4, 300])
async def test_miss_interval_starts_at_completion(
    settings: JwtSettings, key: SigningKey, ttl: int, clock: Clock
) -> None:
    source = KeySource(key)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(source.fetch)) as client:
        cache = JwksCache(settings.jwks_url, client, ttl)
        first = asyncio.create_task(cache.key_for("missing"))
        await asyncio.wait_for(source.started.wait(), 2)
        clock.now = 10
        source.release.set()
        assert await first is None
        clock.now = 10 + min(ttl, 5) - 0.001
        assert await cache.key_for("missing") is None
        assert source.calls == 1
        clock.now = 10 + min(ttl, 5)
        assert await cache.key_for("other") is None
        assert source.calls == 2


@pytest.mark.parametrize(("outcome", "expected_sends"), [("miss", 1), ("503", 1), ("timeout", 3)])
async def test_refresh_and_transport_limits(
    settings: JwtSettings, key: SigningKey, clock: Clock, outcome: str, expected_sends: int
) -> None:
    updates = sends = 0

    async def count(_: httpx2.Request) -> None:
        nonlocal updates
        updates += 1

    def fetch(request: httpx2.Request) -> httpx2.Response:
        nonlocal sends
        sends += 1
        if clock.now < 5:
            if outcome == "timeout":
                raise httpx2.ReadTimeout("timeout", request=request)
            if outcome == "503":
                return httpx2.Response(503)
        return httpx2.Response(200, json={"keys": [key.public]})

    async with create_http_client(
        "jwks", base_url="", timeout=5, transport=httpx2.MockTransport(fetch), retry_delay=0
    ) as client:
        client.event_hooks["request"].append(count)
        cache = JwksCache(settings.jwks_url, client, 300)
        for i in range(8):
            clock.now = 4.999 if i == 7 else 0
            kid = str(i // 2)
            if outcome == "miss":
                assert await cache.key_for(kid) is None
            else:
                with pytest.raises(httpx2.HTTPError if i == 0 else RuntimeError):
                    await cache.key_for(kid)
        assert (updates, sends) == (1, expected_sends)
        clock.now = 5
        assert await cache.key_for("new") is None
        assert await cache.key_for(key.kid)
        assert (updates, sends) == (2, expected_sends + 1)


@pytest.mark.parametrize("invalid_kid", [None, "", 17])
async def test_unusable_keys_do_not_replace_or_extend_cached_keys(
    key: SigningKey, settings: JwtSettings, clock: Clock, invalid_kid: object
) -> None:
    def fetch(_: httpx2.Request) -> httpx2.Response:
        if clock.now == 0:
            return httpx2.Response(200, json={"keys": [key.public]})
        if invalid_kid is None:
            return httpx2.Response(200, content=b"{")
        return httpx2.Response(200, json={"keys": [dict(key.public, kid=invalid_kid)]})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(fetch)) as client:
        verifier = JwtVerifier(settings, client)
        good = key.token(settings)
        await verifier.verify(good)
        clock.now = 299
        with pytest.raises(ValueError, match=r"Expecting|usable"):
            await verifier.verify(SigningKey("new").token(settings))
        await verifier.verify(good)
        clock.now = 301
        with pytest.raises(RuntimeError, match="JWKS"):
            await verifier.verify(good)


@pytest.mark.parametrize("cancel_index", [0, 1])
async def test_one_cancelled_waiter_does_not_stop_refresh(
    key: SigningKey, settings: JwtSettings, cancel_index: int
) -> None:
    source = KeySource(key)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(source.fetch)) as client:
        cache = JwksCache(settings.jwks_url, client, 300)
        first = asyncio.create_task(cache.key_for(key.kid))
        await asyncio.wait_for(source.started.wait(), 2)
        second = asyncio.create_task(cache.key_for(key.kid))
        await asyncio.sleep(0)
        cancelled, remaining = (first, second) if cancel_index == 0 else (second, first)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        source.release.set()
        assert await remaining
        assert source.calls == 1


async def test_last_waiter_drains_refresh_before_client_close(
    key: SigningKey, settings: JwtSettings, clock: Clock
) -> None:
    draining, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
    source = KeySource(key)

    async def fetch(request: httpx2.Request) -> httpx2.Response:
        try:
            return await source.fetch(request)
        except asyncio.CancelledError:
            draining.set()
            await release.wait()
            finished.set()
            raise

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(fetch)) as client:
        cache = JwksCache(settings.jwks_url, client, 300)
        waiter = asyncio.create_task(cache.key_for(key.kid))
        await asyncio.wait_for(source.started.wait(), 2)
        waiter.cancel()
        await asyncio.wait_for(draining.wait(), 2)
        waiter.cancel()
        await asyncio.sleep(0)
        source.release.set()
        try:
            with pytest.raises(RuntimeError, match="JWKS"):
                await cache.key_for(key.kid)
        finally:
            clock.now = 8
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await waiter
        assert finished.is_set()
        clock.now = 12.999
        with pytest.raises(RuntimeError, match="JWKS"):
            await cache.key_for(key.kid)
        assert source.calls == 1
        clock.now = 13
        assert await cache.key_for(key.kid)
        assert source.calls == 2


async def test_expired_key_can_refresh_immediately_at_short_ttl(
    key: SigningKey, settings: JwtSettings, clock: Clock
) -> None:
    source = KeySource(key)
    source.release.set()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(source.fetch)) as client:
        cache = JwksCache(settings.jwks_url, client, 1)
        with patch.object(clock, "monotonic", side_effect=[0, 0, 0.002, 0.002]):
            assert await cache.key_for(key.kid)
        clock.now = 1.001
        assert await cache.key_for(key.kid)
        assert source.calls == 2


async def test_refresh_cancelled_before_first_step_releases_slot(
    key: SigningKey, settings: JwtSettings, clock: Clock
) -> None:
    source = KeySource(key)
    source.release.set()
    shield = asyncio.shield
    cancelled, resume = asyncio.Event(), asyncio.Event()

    async def delay_propagation(task: asyncio.Task[None]) -> None:
        task.cancel()
        try:
            await shield(task)
        except asyncio.CancelledError:
            cancelled.set()
            await resume.wait()
            raise

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(source.fetch)) as client:
        cache = JwksCache(settings.jwks_url, client, 300)
        with patch.object(asyncio, "shield", delay_propagation):
            waiter = asyncio.create_task(cache.key_for(key.kid))
            await asyncio.wait_for(cancelled.wait(), 2)
        clock.now = 4.999
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        with pytest.raises(RuntimeError, match="JWKS"):
            await cache.key_for(key.kid)
        assert source.calls == 0
        clock.now = 5
        assert await cache.key_for(key.kid)


async def test_pre_download_cancellation_precedes_done_callbacks(
    key: SigningKey, settings: JwtSettings, clock: Clock
) -> None:
    source = KeySource(key)
    source.release.set()
    shield = asyncio.shield
    pending: asyncio.Future[asyncio.Task[None]] = asyncio.get_running_loop().create_future()

    def cancel(task: asyncio.Task[None]) -> asyncio.Future[None]:
        task.cancel()
        pending.set_result(task)
        return shield(task)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(source.fetch)) as client:
        cache = JwksCache(settings.jwks_url, client, 300)
        with patch.object(asyncio, "shield", cancel):
            waiter = asyncio.create_task(cache.key_for(key.kid))
            async with asyncio.timeout(2):
                task = await pending
        try:
            assert task.cancelled()
            assert source.calls == 0
            clock.now = 5
            assert await cache.key_for(key.kid)
        finally:
            with pytest.raises(asyncio.CancelledError):
                await waiter
        assert source.calls == 1


async def test_delayed_waiter_rechecks_replaced_keys(
    key: SigningKey, settings: JwtSettings, clock: Clock
) -> None:
    source = KeySource(key)
    source.release.set()
    shield = asyncio.shield
    parked, release = asyncio.Event(), asyncio.Event()

    async def delay(task: asyncio.Task[None]) -> None:
        await shield(task)
        parked.set()
        await release.wait()

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(source.fetch)) as client:
        cache = JwksCache(settings.jwks_url, client, 300)
        with patch.object(asyncio, "shield", delay):
            old = asyncio.create_task(cache.key_for(key.kid))
            await asyncio.wait_for(parked.wait(), 2)
        clock.now = 5
        source.keys = [SigningKey("new").public]
        assert await cache.key_for("new")
        release.set()
        assert await old is None
        assert source.calls == 2
