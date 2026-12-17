"""Offline tests for REQ-FH-021: catalog-only instrument search ranking and validation."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from backend.api.app import create_app
from backend.core.config import Settings
from backend.core.models import AssetClass, InstrumentRecord
from backend.providers.base import BaseMarketProvider
from backend.providers.catalog.sources import BaseCatalogSource
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager
from backend.storage.instrument_catalog import InstrumentCatalog, search_rank
from backend.storage.market_store import ReadThroughStore


def _rec(code: str, name: str, asset_class: AssetClass = AssetClass.EQUITY) -> InstrumentRecord:
    return InstrumentRecord(symbol=f"{code}.US", asset_class=asset_class, listing_exchange="NASDAQ", name_en=name)


FIXTURE = [
    _rec("APP", "AppLovin Corp"),
    _rec("APPF", "AppFolio Inc"),
    _rec("AAPL", "Apple Inc"),
    _rec("AAPU", "Direxion Daily AAPL Bull 2X Shares", AssetClass.ETF),
    _rec("SNAP", "Snapple Holdings"),
    _rec("PINE", "Pineapple Growers"),
    _rec("NVDA", "NVIDIA Corp"),
    _rec("OLDX", "Old Apple Delisted"),
] + [_rec(f"ZZ{i:02d}", f"Zeta Fund {i}", AssetClass.FUND) for i in range(30)]


class _FixtureSource(BaseCatalogSource):
    listing_exchange = "NASDAQ"

    def __init__(self, records: list[InstrumentRecord]) -> None:
        self.records = records

    async def fetch_instruments(self) -> list[InstrumentRecord]:
        return list(self.records)


class _CountingProvider(BaseMarketProvider):
    provider_id = "counting"

    def __init__(self) -> None:
        self.calls = 0

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        self.calls += 1
        return []

    async def fetch_latest_quote(self, symbol):
        self.calls += 1
        return None

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        self.calls += 1
        return []


async def _seeded(tmp_path) -> tuple[DatabaseManager, InstrumentCatalog]:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'search.db'}")
    await db.init_db()
    catalog = InstrumentCatalog(db)
    await catalog.sync(_FixtureSource(FIXTURE))
    await catalog.sync(_FixtureSource([r for r in FIXTURE if r.symbol != "OLDX.US"]))
    return db, catalog


def test_search_rank_tiers() -> None:
    assert search_rank("AAPL", "AAPL.US", "Apple Inc", "aapl") == 0
    assert search_rank("AAPL", "AAPL.US", "Apple Inc", "aapl.us") == 0
    assert search_rank("AAPL", "AAPL.US", "Apple Inc", "AA") == 1
    assert search_rank("AAPL", "AAPL.US", "Apple Inc", "inc") == 2
    assert search_rank("SNAP", "SNAP.US", "Snapple Holdings", "apple") == 3
    assert search_rank("NVDA", "NVDA.US", "NVIDIA Corp", "apple") is None


@pytest.mark.asyncio
async def test_search_orders_exact_prefix_wordprefix_substring(tmp_path) -> None:
    db, catalog = await _seeded(tmp_path)
    try:
        app_results = [r.symbol for r in await catalog.search("app")]
        # exact code APP, then code prefix APPF, then name word-prefix (AppLovin/AppFolio already ranked,
        # Apple Inc), then substring (Pineapple, Snapple) with ties broken by code.
        assert app_results == ["APP.US", "APPF.US", "AAPL.US", "PINE.US", "SNAP.US"]

        apple = [r.symbol for r in await catalog.search("Apple")]
        assert apple == ["AAPL.US", "PINE.US", "SNAP.US"]
        assert "OLDX.US" not in apple  # inactive entries never returned

        aapl = [r.symbol for r in await catalog.search("aapl")]
        assert aapl[0] == "AAPL.US" and aapl[1] == "AAPU.US"

        assert [r.symbol for r in await catalog.search("nvda.us")] == ["NVDA.US"]
        assert len(await catalog.search("zeta")) == 20
        assert await catalog.search("100%") == []
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_search_api_validation_limit_and_no_provider_calls(tmp_path) -> None:
    db, catalog = await _seeded(tmp_path)
    provider = _CountingProvider()
    try:
        app = create_app(
            Settings(database_url="sqlite+aiosqlite:///:memory:"),
            db=db,
            market_store=ReadThroughStore(db, provider),
            pipeline=IntelligencePipeline(db, []),
            instrument_catalog=catalog,
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/v1/instruments/search", params={"q": "apple"})
            assert resp.status_code == 200
            body = resp.json()
            assert body["count"] == 3
            assert body["results"][0]["symbol"] == "AAPL.US"
            assert body["results"][0]["asset_class"] == "EQUITY"
            assert body["results"][0]["listing_exchange"] == "NASDAQ"

            zeta = await client.get("/api/v1/instruments/search", params={"q": "zeta", "limit": 5})
            assert zeta.json()["count"] == 5

            for bad in ["", "x" * 33, "caf" + chr(0xE9), "   "]:
                bad_resp = await client.get("/api/v1/instruments/search", params={"q": bad})
                assert bad_resp.status_code == 422, bad
            too_many = await client.get("/api/v1/instruments/search", params={"q": "a", "limit": 21})
            assert too_many.status_code == 422
        assert provider.calls == 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_search_requires_auth_when_enabled(tmp_path) -> None:
    db, catalog = await _seeded(tmp_path)
    try:
        app = create_app(
            Settings(database_url="sqlite+aiosqlite:///:memory:", auth_enabled=True, auth_secret="s3cret-token-value"),
            db=db,
            market_store=ReadThroughStore(db, _CountingProvider()),
            pipeline=IntelligencePipeline(db, []),
            instrument_catalog=catalog,
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/instruments/search", params={"q": "apple"})).status_code == 401
            ok = await client.get(
                "/api/v1/instruments/search",
                params={"q": "apple"},
                headers={"Authorization": "Bearer s3cret-token-value"},
            )
            assert ok.status_code == 200
    finally:
        await db.close()
