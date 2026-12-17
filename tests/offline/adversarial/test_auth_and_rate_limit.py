"""Adversarial offline tests for cloud auth & per-client rate limiting (REQ-FH-007)."""

from __future__ import annotations

import httpx
import pytest

from backend.ai.gateway import LLMGateway
from backend.api.app import create_app
from backend.api.auth import AuthAndRateLimitMiddleware, SlidingWindowRateLimiter
from backend.core.config import Settings
from backend.providers.base import BaseMarketProvider
from backend.storage.database import DatabaseManager
from backend.storage.market_store import ReadThroughStore


class _EmptyMarketProvider(BaseMarketProvider):
    provider_id = "empty"

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        return []

    async def fetch_latest_quote(self, symbol):
        raise NotImplementedError

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        return []


@pytest.mark.asyncio
async def test_auth_enabled_rejects_unauthenticated_requests_with_401_while_health_is_200(
    tmp_path,
) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'auth.db'}")
    await db.init_db()
    try:
        test_token = "unit-test-cloud-token-value"
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'auth.db'}",
            auth_enabled=True,
            auth_secret=test_token,
            llm_enabled=False,
        )
        app = create_app(
            settings,
            db=db,
            market_store=ReadThroughStore(db, _EmptyMarketProvider()),
            llm_gateway=LLMGateway(enabled=False),
            rate_limiter=SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Health routes stay accessible
            assert (await client.get("/health")).status_code == 200
            assert (await client.get("/api/v1/health")).status_code == 200

            # All non-health routes reject unauthenticated or wrong-token callers with 401
            protected_calls = [
                client.get("/api/v1/market/AAPL.US"),
                client.get("/api/v1/intelligence"),
                client.post("/api/v1/analysis/AAPL.US", json={}),
                client.get("/api/v1/forecast/AAPL.US"),
                client.get("/api/v1/quant/export?symbol=AAPL.US&as_of_ts=2026-12-17T00:00:00Z"),
                client.get("/api/v1/intelligence", headers={"Authorization": "Bearer wrong-token"}),
                client.get("/api/v1/intelligence", headers={"X-API-Key": "wrong-token"}),
            ]
            for coro in protected_calls:
                resp = await coro
                assert resp.status_code == 401

            # Valid Bearer and X-API-Key tokens succeed
            ok_bearer = await client.get(
                "/api/v1/intelligence",
                headers={"Authorization": f"Bearer {test_token}"},
            )
            assert ok_bearer.status_code == 200

            ok_api_key = await client.get(
                "/api/v1/intelligence",
                headers={"X-API-Key": test_token},
            )
            assert ok_api_key.status_code == 200
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_auth_enabled_with_empty_secret_fails_closed_401(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'empty_secret.db'}")
    await db.init_db()
    try:
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'empty_secret.db'}",
            auth_enabled=True,
            auth_secret="",
            llm_enabled=False,
        )
        app = create_app(
            settings,
            db=db,
            market_store=ReadThroughStore(db, _EmptyMarketProvider()),
            llm_gateway=LLMGateway(enabled=False),
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/api/v1/intelligence", headers={"Authorization": "Bearer anything"})
            assert resp.status_code == 401
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_per_client_rate_limiting_returns_429_and_recovers_after_window(tmp_path) -> None:
    now = [1000.0]

    def _clock() -> float:
        return now[0]

    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'ratelimit.db'}")
    await db.init_db()
    try:
        test_token = "unit-test-rate-limit-token"
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'ratelimit.db'}",
            auth_enabled=True,
            auth_secret=test_token,
            llm_enabled=False,
        )
        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=10.0, clock=_clock)
        app = create_app(
            settings,
            db=db,
            market_store=ReadThroughStore(db, _EmptyMarketProvider()),
            llm_gateway=LLMGateway(enabled=False),
            rate_limiter=limiter,
        )
        headers = {"Authorization": f"Bearer {test_token}"}
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            assert (await client.get("/api/v1/intelligence", headers=headers)).status_code == 200
            assert (await client.get("/api/v1/intelligence", headers=headers)).status_code == 200

            blocked = await client.get("/api/v1/intelligence", headers=headers)
            assert blocked.status_code == 429
            assert int(blocked.headers["retry-after"]) >= 1

            # Advance synthetic clock past window -> allowed again
            now[0] += 11.0
            recovered = await client.get("/api/v1/intelligence", headers=headers)
            assert recovered.status_code == 200
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_auth_disabled_allows_local_personal_access(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'local.db'}")
    await db.init_db()
    try:
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'local.db'}",
            auth_enabled=False,
            llm_enabled=False,
        )
        app = create_app(
            settings,
            db=db,
            market_store=ReadThroughStore(db, _EmptyMarketProvider()),
            llm_gateway=LLMGateway(enabled=False),
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/api/v1/intelligence")
            assert resp.status_code == 200
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_non_ascii_token_returns_401_and_failed_logins_are_rate_limited(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'non_ascii.db'}")
    await db.init_db()
    try:
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'non_ascii.db'}",
            auth_enabled=True,
            auth_secret="unit-test-secret-token-value",
            trust_proxy_headers=True,
            llm_enabled=False,
        )
        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0)
        app = create_app(
            settings,
            db=db,
            market_store=ReadThroughStore(db, _EmptyMarketProvider()),
            llm_gateway=LLMGateway(enabled=False),
            rate_limiter=limiter,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Non-ASCII latin-1 token must return 401 (never 500 TypeError)
            r1 = await client.get(
                "/api/v1/intelligence",
                headers=httpx.Headers(
                    [(b"authorization", b"Bearer \xe9\xe8"), (b"x-real-ip", b"203.0.113.10")]
                ),
            )
            assert r1.status_code == 401

            r2 = await client.get(
                "/api/v1/intelligence",
                headers={"Authorization": "Bearer wrong", "X-Real-IP": "203.0.113.10"},
            )
            assert r2.status_code == 401

            # 3rd failed login from same client IP hits 429 rate limit
            r3 = await client.get(
                "/api/v1/intelligence",
                headers={"Authorization": "Bearer wrong", "X-Real-IP": "203.0.113.10"},
            )
            assert r3.status_code == 429

            # Separate client IP still has its own independent bucket
            r_other = await client.get(
                "/api/v1/intelligence",
                headers={
                    "Authorization": "Bearer unit-test-secret-token-value",
                    "X-Real-IP": "203.0.113.11",
                },
            )
            assert r_other.status_code == 200
    finally:
        await db.close()


# ---------------------------------------------------------------------------
# SlidingWindowRateLimiter: bounded memory (LRU eviction) and expiry boundaries
# ---------------------------------------------------------------------------

_PROXY_TEST_TOKEN = "unit-test-proxy-token-value"


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


@pytest.mark.asyncio
async def test_rate_limiter_evicts_least_recently_used_client_when_max_clients_exceeded() -> None:
    clock = _FakeClock()
    limiter = SlidingWindowRateLimiter(max_requests=1, window_seconds=60.0, max_clients=2, clock=clock)

    assert (await limiter.check("client-a")).allowed is True
    assert (await limiter.check("client-b")).allowed is True

    # Touching client-a (even when blocked) refreshes its recency -> LRU order is [b, a]
    assert (await limiter.check("client-a")).allowed is False

    # Inserting client-c must evict client-b (least recently used), not client-a
    assert (await limiter.check("client-c")).allowed is True
    assert len(limiter._buckets) == 2

    still_blocked = await limiter.check("client-a")
    assert still_blocked.allowed is False, "Recently used client must survive LRU eviction"
    assert still_blocked.retry_after_seconds >= 1

    # client-b was evicted, so its history is forgotten and it receives a fresh bucket
    fresh_b = await limiter.check("client-b")
    assert fresh_b.allowed is True
    assert fresh_b.remaining == 0
    assert len(limiter._buckets) <= limiter.max_clients


@pytest.mark.asyncio
async def test_rate_limiter_memory_never_exceeds_max_clients_under_ip_rotation() -> None:
    clock = _FakeClock()
    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60.0, max_clients=10, clock=clock)

    for idx in range(500):
        decision = await limiter.check(f"198.51.100.{idx % 256}-{idx}")
        assert decision.allowed is True
        assert len(limiter._buckets) <= 10

    assert len(limiter._buckets) == 10
    # Only the 10 most recent keys are retained
    assert list(limiter._buckets)[-1] == "198.51.100.243-499"
    assert "198.51.100.0-0" not in limiter._buckets


@pytest.mark.asyncio
async def test_rate_limiter_expires_requests_exactly_at_window_boundary_and_cleans_bucket() -> None:
    clock = _FakeClock(start=0.0)
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=10.0, clock=clock)

    first = await limiter.check("client-x")
    assert (first.allowed, first.remaining) == (True, 1)
    second = await limiter.check("client-x")
    assert (second.allowed, second.remaining) == (True, 0)

    clock.now = 3.0
    blocked = await limiter.check("client-x")
    assert blocked.allowed is False
    assert blocked.remaining == 0
    assert blocked.retry_after_seconds == 7  # ceil(0 + 10 - 3)

    # Just before the window closes: still blocked, retry-after never drops below 1
    clock.now = 9.999
    nearly = await limiter.check("client-x")
    assert nearly.allowed is False
    assert nearly.retry_after_seconds == 1

    # Exactly at the window edge, entries with ts <= now - window are purged
    clock.now = 10.0
    recovered = await limiter.check("client-x")
    assert recovered.allowed is True
    assert recovered.remaining == 1
    assert list(limiter._buckets["client-x"]) == [10.0]


@pytest.mark.asyncio
async def test_rate_limiter_expired_bucket_is_dropped_and_does_not_consume_client_capacity() -> None:
    clock = _FakeClock(start=0.0)
    limiter = SlidingWindowRateLimiter(max_requests=1, window_seconds=5.0, max_clients=2, clock=clock)

    assert (await limiter.check("client-a")).allowed is True
    assert (await limiter.check("client-b")).allowed is True

    clock.now = 100.0
    # client-a's stale bucket is removed before re-insertion, so capacity check does not evict client-b
    assert (await limiter.check("client-a")).allowed is True
    assert set(limiter._buckets) == {"client-a", "client-b"}
    assert list(limiter._buckets) == ["client-b", "client-a"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_requests": 0},
        {"max_requests": -1},
        {"window_seconds": 0.0},
        {"window_seconds": -5.0},
        {"max_clients": 0},
    ],
)
def test_rate_limiter_rejects_non_positive_configuration(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        SlidingWindowRateLimiter(**kwargs)


# ---------------------------------------------------------------------------
# Client key derivation behind reverse proxies
# ---------------------------------------------------------------------------


async def _ok_json_app(scope, receive, send) -> None:
    body = b'{"ok": true}'
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("latin-1")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


def _guarded_client(*, trust_proxy_headers: bool, max_requests: int = 1) -> httpx.AsyncClient:
    limiter = SlidingWindowRateLimiter(max_requests=max_requests, window_seconds=60.0, clock=_FakeClock())
    middleware = AuthAndRateLimitMiddleware(
        _ok_json_app,
        auth_enabled=True,
        auth_secret=_PROXY_TEST_TOKEN,
        rate_limiter=limiter,
        trust_proxy_headers=trust_proxy_headers,
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=middleware), base_url="http://testserver")


@pytest.mark.asyncio
async def test_trusted_proxy_uses_rightmost_xff_hop_so_spoofed_leftmost_ip_cannot_bypass_limit() -> None:
    auth = {"Authorization": f"Bearer {_PROXY_TEST_TOKEN}"}
    async with _guarded_client(trust_proxy_headers=True) as client:
        first = await client.get(
            "/api/v1/intelligence",
            headers={**auth, "X-Forwarded-For": "198.51.100.7, 10.0.0.5"},
        )
        assert first.status_code == 200

        # Attacker rotates the client-controlled leftmost hop; rightmost proxy-appended hop is unchanged
        for spoofed in ("203.0.113.99, 10.0.0.5", "192.0.2.1,198.51.100.8 , 10.0.0.5", "10.0.0.5"):
            blocked = await client.get(
                "/api/v1/intelligence",
                headers={**auth, "X-Forwarded-For": spoofed},
            )
            assert blocked.status_code == 429, f"Spoofed XFF {spoofed!r} bypassed rate limiting"
            assert int(blocked.headers["retry-after"]) >= 1

        # A genuinely different rightmost hop gets an independent bucket
        other = await client.get(
            "/api/v1/intelligence",
            headers={**auth, "X-Forwarded-For": "198.51.100.7, 10.0.0.6"},
        )
        assert other.status_code == 200


@pytest.mark.asyncio
async def test_trusted_proxy_prefers_x_real_ip_over_x_forwarded_for() -> None:
    auth = {"Authorization": f"Bearer {_PROXY_TEST_TOKEN}"}
    async with _guarded_client(trust_proxy_headers=True) as client:
        r1 = await client.get(
            "/api/v1/intelligence",
            headers={**auth, "X-Real-IP": "192.0.2.50", "X-Forwarded-For": "198.51.100.1, 10.0.0.5"},
        )
        assert r1.status_code == 200

        # Same XFF but different X-Real-IP -> separate bucket (XFF must be ignored when X-Real-IP is set)
        r2 = await client.get(
            "/api/v1/intelligence",
            headers={**auth, "X-Real-IP": "192.0.2.51", "X-Forwarded-For": "198.51.100.1, 10.0.0.5"},
        )
        assert r2.status_code == 200

        # Same X-Real-IP with a completely different XFF chain -> same bucket -> 429
        r3 = await client.get(
            "/api/v1/intelligence",
            headers={**auth, "X-Real-IP": "192.0.2.50", "X-Forwarded-For": "203.0.113.9, 10.0.0.99"},
        )
        assert r3.status_code == 429

        # Without X-Real-IP the rightmost XFF hop is used, sharing the bucket keyed by that address
        r4 = await client.get(
            "/api/v1/intelligence",
            headers={**auth, "X-Forwarded-For": "203.0.113.9, 192.0.2.50"},
        )
        assert r4.status_code == 429


@pytest.mark.asyncio
async def test_untrusted_proxy_headers_are_ignored_so_rotation_cannot_bypass_limit() -> None:
    auth = {"Authorization": f"Bearer {_PROXY_TEST_TOKEN}"}
    async with _guarded_client(trust_proxy_headers=False) as client:
        first = await client.get(
            "/api/v1/intelligence",
            headers={**auth, "X-Real-IP": "192.0.2.1", "X-Forwarded-For": "192.0.2.1"},
        )
        assert first.status_code == 200

        rotated = await client.get(
            "/api/v1/intelligence",
            headers={**auth, "X-Real-IP": "192.0.2.2", "X-Forwarded-For": "192.0.2.2"},
        )
        assert rotated.status_code == 429


# ---------------------------------------------------------------------------
# CORS preflight under AUTH_ENABLED=true
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_options_preflight_passes_without_401_and_does_not_consume_rate_limit(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'preflight.db'}")
    await db.init_db()
    try:
        test_token = "unit-test-preflight-token"
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'preflight.db'}",
            auth_enabled=True,
            auth_secret=test_token,
            llm_enabled=False,
        )
        app = create_app(
            settings,
            db=db,
            market_store=ReadThroughStore(db, _EmptyMarketProvider()),
            llm_gateway=LLMGateway(enabled=False),
            rate_limiter=SlidingWindowRateLimiter(max_requests=1, window_seconds=60.0, clock=_FakeClock()),
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for path in ("/api/v1/intelligence", "/api/v1/market/AAPL.US", "/api/v1/analysis/AAPL.US"):
                preflight = await client.options(
                    path,
                    headers={
                        "Origin": "http://localhost:5173",
                        "Access-Control-Request-Method": "POST" if "analysis" in path else "GET",
                        "Access-Control-Request-Headers": "Authorization, Content-Type",
                    },
                )
                assert preflight.status_code == 200, f"Preflight to {path} was blocked"
                assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"

            # Non-CORS OPTIONS still bypasses auth (never 401/429), even without credentials
            bare_options = await client.options("/api/v1/intelligence")
            assert bare_options.status_code not in (401, 429)

            # Preflights did not consume the single allowed request in the bucket
            real = await client.get(
                "/api/v1/intelligence",
                headers={"Authorization": f"Bearer {test_token}"},
            )
            assert real.status_code == 200

            # And non-OPTIONS requests without credentials remain rejected
            again = await client.get("/api/v1/intelligence")
            assert again.status_code in (401, 429)
            assert again.status_code != 200
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_options_request_reaches_inner_app_without_token_at_middleware_level() -> None:
    async with _guarded_client(trust_proxy_headers=False, max_requests=1) as client:
        for _ in range(3):
            resp = await client.options("/api/v1/analysis/AAPL.US")
            assert resp.status_code == 200
            assert resp.json() == {"ok": True}

        # GET without token is still rejected
        unauth = await client.get("/api/v1/analysis/AAPL.US")
        assert unauth.status_code == 401
        assert unauth.headers["www-authenticate"] == "Bearer"
