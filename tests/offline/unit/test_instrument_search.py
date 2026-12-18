"""Offline tests for REQ-FH-034 (superseding REQ-FH-021): catalog-only instrument search ranking,
validation, filters, paging and total count."""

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


class _HkSource(BaseCatalogSource):
    listing_exchange = "HKEX"

    async def fetch_instruments(self) -> list[InstrumentRecord]:
        return [
            InstrumentRecord(symbol="0939.HK", asset_class=AssetClass.EQUITY, listing_exchange="HKEX", name_en="China Construction Bank"),
            InstrumentRecord(symbol="2800.HK", asset_class=AssetClass.ETF, listing_exchange="HKEX", name_en="Tracker Fund of Hong Kong"),
        ]


@pytest.mark.asyncio
async def test_search_page_filters_count_and_offsets(tmp_path) -> None:
    """REQ-FH-034: total counts filtered matches; offset pages concatenate to the ranked list."""
    db, catalog = await _seeded(tmp_path)
    try:
        await catalog.sync(_HkSource())
        full = await catalog.search_page("zeta", 20)
        assert full.total == 30 and len(full.results) == 20
        second = await catalog.search_page("zeta", 20, offset=20)
        assert second.total == 30 and len(second.results) == 10
        every = [r.symbol for r in full.results + second.results]
        assert len(set(every)) == 30
        assert every == sorted(every)  # same rank tier, ties by code
        assert (await catalog.search_page("zeta", 20, offset=40)).results == []

        funds = await catalog.search_page("a", 20, asset_class=AssetClass.FUND)
        assert funds.total == 30 and all(r.asset_class is AssetClass.FUND for r in funds.results)
        etfs = await catalog.search_page("a", 20, asset_class=AssetClass.ETF)
        assert {r.symbol for r in etfs.results} == {"AAPU.US", "2800.HK"}

        hk = await catalog.search_page("china", 20, listing_exchange="HKEX")
        assert [r.symbol for r in hk.results] == ["0939.HK"] and hk.total == 1
        both = await catalog.search_page("a", 20, asset_class=AssetClass.ETF, listing_exchange="NASDAQ")
        assert [r.symbol for r in both.results] == ["AAPU.US"]

        # Without filters the first page equals the REQ-FH-021 behaviour.
        assert [r.symbol for r in (await catalog.search_page("app")).results] == [
            "APP.US", "APPF.US", "AAPL.US", "PINE.US", "SNAP.US"
        ]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_search_api_paging_filters_and_validation(tmp_path) -> None:
    db, catalog = await _seeded(tmp_path)
    provider = _CountingProvider()
    try:
        await catalog.sync(_HkSource())
        app = create_app(
            Settings(database_url="sqlite+aiosqlite:///:memory:"),
            db=db,
            market_store=ReadThroughStore(db, provider),
            pipeline=IntelligencePipeline(db, []),
            instrument_catalog=catalog,
        )
        url = "/api/v1/instruments/search"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            first = (await client.get(url, params={"q": "zeta"})).json()
            second = (await client.get(url, params={"q": "zeta", "offset": 20})).json()
            assert (first["total"], first["count"], first["offset"]) == (30, 20, 0)
            assert (second["total"], second["count"], second["offset"]) == (30, 10, 20)
            assert not {r["symbol"] for r in first["results"]} & {r["symbol"] for r in second["results"]}

            hk = (await client.get(url, params={"q": "china", "listing_exchange": "hkex"})).json()
            assert [r["symbol"] for r in hk["results"]] == ["0939.HK"]
            etf = (await client.get(url, params={"q": "a", "asset_class": "ETF"})).json()
            assert etf["total"] == 2

            plain = (await client.get(url, params={"q": "apple"})).json()
            assert [r["symbol"] for r in plain["results"]] == ["AAPL.US", "PINE.US", "SNAP.US"]
            assert plain["total"] == 3

            for params in (
                {"q": "a", "offset": 981},
                {"q": "a", "offset": -1},
                {"q": "a", "asset_class": "CRYPTO"},
                {"q": "a", "listing_exchange": "NYSE"},
            ):
                assert (await client.get(url, params=params)).status_code == 422, params
        assert provider.calls == 0
    finally:
        await db.close()
