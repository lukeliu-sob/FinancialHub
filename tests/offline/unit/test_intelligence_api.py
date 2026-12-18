"""Offline unit tests for intelligence listing, facets, and refresh API (M3.5; REQ-FH-016, REQ-FH-037)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from backend.api.app import create_app
from backend.core.config import Settings
from backend.core.models import CredibilityTier, IntelligenceItem, OHLCVBar
from backend.providers.base import BaseIntelligenceCollector, BaseMarketProvider, ProviderUnavailableError
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager
from backend.storage.market_store import ReadThroughStore


class _StubMarketProvider(BaseMarketProvider):
    provider_id = "stub_market"

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        return [
            OHLCVBar(
                symbol=symbol,
                bar_timestamp=datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc),
                open=200.0,
                high=205.0,
                low=198.0,
                close=204.0,
                adjusted_close=204.0,
                volume=100000,
                source="stub_market",
            )
        ]

    async def fetch_latest_quote(self, symbol):
        raise NotImplementedError

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        return []


class _MockFeedCollector(BaseIntelligenceCollector):
    source_id = "mock_fed_rss"
    source_type = "rss"
    credibility_tier = CredibilityTier.T1_OFFICIAL

    async def collect(self, query=None, limit=20):
        if query:
            return []
        return [
            IntelligenceItem(
                source_id=self.source_id,
                source_type=self.source_type,
                credibility_tier=self.credibility_tier,
                title="Federal Reserve policy statement",
                url="https://www.federalreserve.gov/newsevents/pressreleases/test.htm",
                raw_text="Rates held steady.",
                published_at=datetime(2026, 12, 16, 14, 0, tzinfo=timezone.utc),
                category="macro",
            )
        ]


class _MockSymbolNewsCollector(BaseIntelligenceCollector):
    source_id = "mock_eodhd_news"
    source_type = "news_api"
    credibility_tier = CredibilityTier.T2_MEDIA

    async def collect(self, query=None, limit=20):
        sym = query or "MSFT.US"
        return [
            IntelligenceItem(
                source_id=self.source_id,
                source_type=self.source_type,
                credibility_tier=self.credibility_tier,
                title=f"{sym} quarterly update",
                url=f"https://example.com/news/{sym.lower()}",
                raw_text=f"Revenue beat expectations for {sym}.",
                published_at=datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc),
                related_symbols=[sym],
                category="ticker",
            )
        ]


class _FailingSecretCollector(BaseIntelligenceCollector):
    source_id = "failing_secret_source"
    source_type = "news_api"
    credibility_tier = CredibilityTier.T3_SOCIAL

    async def collect(self, query=None, limit=20):
        raise ProviderUnavailableError("GET https://upstream.local/news?api_token=super_secret_999 failed 503")


@pytest.mark.asyncio
async def test_intelligence_refresh_and_facet_filtering(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'intel_api.db'}")
    await db.init_db()
    try:
        pipeline = IntelligencePipeline(
            db,
            [_MockFeedCollector(), _MockSymbolNewsCollector(), _FailingSecretCollector()],
        )
        app = create_app(
            Settings(database_url=db.database_url, auth_enabled=False),
            db=db,
            market_store=ReadThroughStore(db, _StubMarketProvider()),
            pipeline=pipeline,
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Trigger global refresh: 2 collectors succeed, 1 fails with secret redacted
            resp = await client.post("/api/v1/intelligence/refresh", json={"limit_per_source": 10})
            assert resp.status_code == 200
            body = resp.json()
            assert body["status"] == "ok"
            assert body["symbol"] is None
            assert body["items_persisted"] == 2
            failed_reports = [r for r in body["reports"] if r["status"] == "failed"]
            assert len(failed_reports) == 1
            assert "super_secret_999" not in (failed_reports[0]["error"] or "")
            assert "api_token=[REDACTED]" in (failed_reports[0]["error"] or "")

            # List all intelligence with facets
            list_resp = await client.get("/api/v1/intelligence")
            assert list_resp.status_code == 200
            listed = list_resp.json()
            assert listed["count"] == 2
            assert listed["total_cached"] == 2
            assert listed["tier_counts"]["T1_OFFICIAL"] == 1
            assert listed["tier_counts"]["T2_MEDIA"] == 1
            assert listed["tier_counts"]["T3_SOCIAL"] == 0
            assert set(listed["available_sources"]) == {"mock_fed_rss", "mock_eodhd_news"}

            # Filter by source_id
            src_resp = await client.get("/api/v1/intelligence", params={"source_id": "mock_fed_rss"})
            assert src_resp.status_code == 200
            src_data = src_resp.json()
            assert src_data["count"] == 1
            assert src_data["items"][0]["source_id"] == "mock_fed_rss"

            # Per-symbol refresh for AAPL.US
            sym_resp = await client.post(
                "/api/v1/intelligence/refresh",
                json={"symbol": "aapl.us", "limit_per_source": 5},
            )
            assert sym_resp.status_code == 200
            sym_body = sym_resp.json()
            assert sym_body["symbol"] == "AAPL.US"
            assert sym_body["items_persisted"] == 1

            # Invalid symbol rejected with 400
            bad_resp = await client.post("/api/v1/intelligence/refresh", json={"symbol": "INVALID"})
            assert bad_resp.status_code == 400
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_symbol_refresh_then_market_view_and_auth_protection(tmp_path) -> None:
    """Symbol news reaches the market view via POST refresh; GET never ingests (REQ-FH-016, REQ-FH-018)."""
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'intel_auth.db'}")
    await db.init_db()
    try:
        pipeline = IntelligencePipeline(db, [_MockSymbolNewsCollector()])
        app = create_app(
            Settings(database_url=db.database_url, auth_enabled=True, auth_secret="test-secret-token"),
            db=db,
            market_store=ReadThroughStore(db, _StubMarketProvider()),
            pipeline=pipeline,
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            unauth = await client.post("/api/v1/intelligence/refresh", json={})
            assert unauth.status_code == 401

            headers = {"Authorization": "Bearer test-secret-token"}
            before = await client.get(
                "/api/v1/market/AAPL.US",
                params={"mode": "beginner", "refresh_news": "true"},
                headers=headers,
            )
            assert before.status_code == 200
            assert before.json()["intelligence_feed"] == []

            refresh = await client.post(
                "/api/v1/intelligence/refresh", json={"symbol": "aapl.us"}, headers=headers
            )
            assert refresh.status_code == 200
            assert refresh.json()["symbol"] == "AAPL.US"

            view_resp = await client.get(
                "/api/v1/market/AAPL.US", params={"mode": "beginner"}, headers=headers
            )
            assert view_resp.status_code == 200
            view_data = view_resp.json()
            assert view_data["symbol"] == "AAPL.US"
            assert len(view_data["intelligence_feed"]) == 1
            assert "AAPL.US" in view_data["intelligence_feed"][0]["related_symbols"]
    finally:
        await db.close()


class _StaticSourceCollector(BaseIntelligenceCollector):
    source_type = "rss"

    def __init__(self, source_id: str, tier: CredibilityTier, hour: int) -> None:
        super().__init__()
        self.source_id = source_id
        self.credibility_tier = tier
        self._hour = hour

    async def collect(self, query=None, limit=20):
        return [
            IntelligenceItem(
                source_id=self.source_id,
                source_type=self.source_type,
                credibility_tier=self.credibility_tier,
                title=f"Headline from {self.source_id}",
                url=f"https://example.com/{self.source_id}",
                raw_text=f"Body from {self.source_id}.",
                published_at=datetime(2026, 12, 16, self._hour, 0, tzinfo=timezone.utc),
                category="macro",
            )
        ]


@pytest.mark.asyncio
async def test_source_include_and_exclude_filters(tmp_path) -> None:
    """REQ-FH-037: repeatable include/exclude source filters; facets ignore them; 20-value cap."""
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'intel_sources.db'}")
    await db.init_db()
    try:
        pipeline = IntelligencePipeline(
            db,
            [
                _StaticSourceCollector("src_a", CredibilityTier.T1_OFFICIAL, 10),
                _StaticSourceCollector("src_b", CredibilityTier.T2_MEDIA, 11),
                _StaticSourceCollector("src_c", CredibilityTier.T2_MEDIA, 12),
                _StaticSourceCollector("src_d", CredibilityTier.T3_SOCIAL, 13),
            ],
        )
        app = create_app(
            Settings(database_url=db.database_url, auth_enabled=False),
            db=db,
            market_store=ReadThroughStore(db, _StubMarketProvider()),
            pipeline=pipeline,
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.post("/api/v1/intelligence/refresh", json={})).json()["items_persisted"] == 4

            async def sources(params) -> tuple[list[str], dict]:
                resp = await client.get("/api/v1/intelligence", params=params)
                assert resp.status_code == 200
                body = resp.json()
                return sorted(i["source_id"] for i in body["items"]), body

            baseline_ids, baseline = await sources({})
            assert baseline_ids == ["src_a", "src_b", "src_c", "src_d"]
            assert baseline["source_tiers"] == {
                "src_a": "T1_OFFICIAL",
                "src_b": "T2_MEDIA",
                "src_c": "T2_MEDIA",
                "src_d": "T3_SOCIAL",
            }

            include_ids, include_body = await sources([("source_id", "src_a"), ("source_id", "src_b")])
            assert include_ids == ["src_a", "src_b"]
            exclude_ids, exclude_body = await sources([("exclude_source_id", "src_a")])
            assert exclude_ids == ["src_b", "src_c", "src_d"]
            both_ids, _ = await sources(
                [("source_id", "src_a"), ("source_id", "src_b"), ("exclude_source_id", "src_b")]
            )
            assert both_ids == ["src_a"]
            single_ids, _ = await sources({"source_id": "src_c"})
            assert single_ids == ["src_c"]
            unknown_ids, unknown_body = await sources({"source_id": "no_such_source"})
            assert unknown_ids == [] and unknown_body["count"] == 0

            # Limit applies after filtering: newest non-excluded item first.
            limited_ids, limited = await sources([("exclude_source_id", "src_d"), ("limit", "1")])
            assert limited_ids == ["src_c"] and limited["count"] == 1

            for body in (include_body, exclude_body, unknown_body):
                assert body["available_sources"] == baseline["available_sources"]
                assert body["tier_counts"] == baseline["tier_counts"]
                assert body["total_cached"] == 4

            too_many = [("source_id", f"s{i}") for i in range(21)]
            assert (await client.get("/api/v1/intelligence", params=too_many)).status_code == 422
            too_many_ex = [("exclude_source_id", f"s{i}") for i in range(21)]
            assert (await client.get("/api/v1/intelligence", params=too_many_ex)).status_code == 422
            twenty = [("exclude_source_id", f"s{i}") for i in range(20)]
            assert (await client.get("/api/v1/intelligence", params=twenty)).status_code == 200
    finally:
        await db.close()
