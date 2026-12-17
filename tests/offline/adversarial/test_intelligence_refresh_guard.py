"""Adversarial tests for REQ-FH-018: no GET-triggered ingestion; refresh rate-limited per client."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from backend.api.app import REFRESH_MAX_REQUESTS, create_app
from backend.api.auth import SlidingWindowRateLimiter
from backend.core.config import Settings
from backend.core.models import CredibilityTier, IntelligenceItem, OHLCVBar
from backend.providers.base import BaseIntelligenceCollector, BaseMarketProvider
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager
from backend.storage.market_store import ReadThroughStore


class _StubMarketProvider(BaseMarketProvider):
    provider_id = "stub_market"

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        return [
            OHLCVBar(
                symbol=symbol,
                bar_timestamp=datetime(2026, 12, 16, tzinfo=timezone.utc),
                open=1.0,
                high=1.0,
                low=1.0,
                close=1.0,
                adjusted_close=1.0,
                volume=1,
                source="stub_market",
            )
        ]

    async def fetch_latest_quote(self, symbol):
        raise NotImplementedError

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        return []


class _CountingCollector(BaseIntelligenceCollector):
    source_id = "counting_news"
    source_type = "news_api"
    credibility_tier = CredibilityTier.T2_MEDIA

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    async def collect(self, query=None, limit=20):
        self.calls += 1
        return [
            IntelligenceItem(
                source_id=self.source_id,
                source_type=self.source_type,
                credibility_tier=self.credibility_tier,
                title=f"item {self.calls} {query}",
                raw_text="body",
                published_at=datetime(2026, 12, 16, 12, self.calls % 60, tzinfo=timezone.utc),
                related_symbols=[query] if query else [],
            )
        ]


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
async def env(tmp_path):
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'refresh_guard.db'}")
    await db.init_db()
    collector = _CountingCollector()
    yield db, collector
    await db.close()


def _app(db, collector, *, auth_enabled=False, clock=None):
    refresh_limiter = None
    if clock is not None:
        refresh_limiter = SlidingWindowRateLimiter(max_requests=REFRESH_MAX_REQUESTS, window_seconds=60.0, clock=clock)
    return create_app(
        Settings(database_url=db.database_url, auth_enabled=auth_enabled, auth_secret="test-secret-token"),
        db=db,
        market_store=ReadThroughStore(db, _StubMarketProvider()),
        pipeline=IntelligencePipeline(db, [collector]),
        rate_limiter=SlidingWindowRateLimiter(max_requests=1000, window_seconds=60.0),
        refresh_rate_limiter=refresh_limiter,
    )


def _client(app, ip="10.0.0.1", token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return AsyncClient(transport=ASGITransport(app=app, client=(ip, 5000)), base_url="http://test", headers=headers)


async def test_market_get_with_refresh_news_does_not_run_collectors(env) -> None:
    db, collector = env
    async with _client(_app(db, collector)) as client:
        resp = await client.get("/api/v1/market/AAPL.US", params={"refresh_news": "true"})
    assert resp.status_code == 200
    assert collector.calls == 0


async def test_no_get_route_triggers_ingestion(env) -> None:
    db, collector = env
    app = _app(db, collector)
    get_paths = [
        r.path.replace("{symbol}", "AAPL.US")
        for r in app.routes
        if isinstance(r, APIRoute) and "GET" in (r.methods or set())
    ]
    assert len(get_paths) >= 6, get_paths
    async with _client(app) as client:
        for path in get_paths:
            resp = await client.get(path, params={"refresh_news": "true", "refresh": "true"})
            assert resp.status_code < 500, (path, resp.status_code)
    assert collector.calls == 0


async def test_seventh_refresh_in_window_rejected_without_auth(env) -> None:
    db, collector = env
    async with _client(_app(db, collector, auth_enabled=False)) as client:
        for i in range(REFRESH_MAX_REQUESTS):
            resp = await client.post("/api/v1/intelligence/refresh", json={})
            assert resp.status_code == 200, i
        blocked = await client.post("/api/v1/intelligence/refresh", json={})
    assert REFRESH_MAX_REQUESTS == 6
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert collector.calls == REFRESH_MAX_REQUESTS, "rejected request must not reach collectors"


async def test_invalid_symbol_attempts_still_consume_budget(env) -> None:
    db, collector = env
    async with _client(_app(db, collector)) as client:
        for _ in range(REFRESH_MAX_REQUESTS):
            resp = await client.post("/api/v1/intelligence/refresh", json={"symbol": "NOT A SYMBOL"})
            assert resp.status_code == 400
        blocked = await client.post("/api/v1/intelligence/refresh", json={})
    assert blocked.status_code == 429
    assert collector.calls == 0


async def test_refresh_limit_with_auth_enabled(env) -> None:
    db, collector = env
    app = _app(db, collector, auth_enabled=True)
    async with _client(app) as anon:
        assert (await anon.post("/api/v1/intelligence/refresh", json={})).status_code == 401
    async with _client(app, token="test-secret-token") as client:
        statuses = [(await client.post("/api/v1/intelligence/refresh", json={})).status_code for _ in range(7)]
    assert statuses == [200] * 6 + [429]


async def test_refresh_budget_is_per_client(env) -> None:
    db, collector = env
    app = _app(db, collector)
    async with _client(app, ip="10.0.0.1") as a:
        for _ in range(REFRESH_MAX_REQUESTS):
            await a.post("/api/v1/intelligence/refresh", json={})
        assert (await a.post("/api/v1/intelligence/refresh", json={})).status_code == 429
    async with _client(app, ip="10.0.0.2") as b:
        assert (await b.post("/api/v1/intelligence/refresh", json={})).status_code == 200


async def test_refresh_budget_recovers_after_window(env) -> None:
    db, collector = env
    clock = _Clock()
    async with _client(_app(db, collector, clock=clock)) as client:
        for _ in range(REFRESH_MAX_REQUESTS):
            await client.post("/api/v1/intelligence/refresh", json={})
        assert (await client.post("/api/v1/intelligence/refresh", json={})).status_code == 429
        clock.now += 61.0
        assert (await client.post("/api/v1/intelligence/refresh", json={})).status_code == 200
