"""Offline tests for REQ-FH-022: server-persisted Watchlist API and worker union."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from backend.api.app import create_app
from backend.core.config import Settings
from backend.core.models import AssetClass, InstrumentRecord, OHLCVBar
from backend.providers.base import BaseIntelligenceCollector, BaseMarketProvider
from backend.core.models import CredibilityTier
from backend.providers.catalog.sources import BaseCatalogSource
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager
from backend.storage.instrument_catalog import InstrumentCatalog
from backend.storage.market_store import ReadThroughStore
from backend.storage.watchlist_store import WatchlistStore
from backend.worker.scheduler import WorkerScheduler


class _FixtureSource(BaseCatalogSource):
    listing_exchange = "NASDAQ"

    def __init__(self, codes: list[str]) -> None:
        self.codes = codes

    async def fetch_instruments(self) -> list[InstrumentRecord]:
        return [
            InstrumentRecord(symbol=f"{c}.US", asset_class=AssetClass.EQUITY, listing_exchange="NASDAQ", name_en=f"{c} Corp")
            for c in self.codes
        ]


class _RecordingProvider(BaseMarketProvider):
    provider_id = "recording"

    def __init__(self) -> None:
        self.symbols: list[str] = []

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        self.symbols.append(symbol)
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
                source="recording",
            )
        ]

    async def fetch_latest_quote(self, symbol):
        return None

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        return []


class _QueryRecordingCollector(BaseIntelligenceCollector):
    source_id = "query_recorder"
    source_type = "news_api"
    credibility_tier = CredibilityTier.T2_MEDIA

    def __init__(self) -> None:
        super().__init__()
        self.queries: list[str | None] = []

    async def collect(self, query=None, limit=20):
        self.queries.append(query)
        return []


CODES = ["AAPL", "MSFT", "NVDA", "OLDX"]


async def _db(tmp_path, name: str = "watchlist.db") -> DatabaseManager:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / name}")
    await db.init_db()
    return db


def _app(db: DatabaseManager, **kwargs):
    return create_app(
        Settings(database_url="sqlite+aiosqlite:///:memory:"),
        db=db,
        market_store=ReadThroughStore(db, _RecordingProvider()),
        pipeline=IntelligencePipeline(db, []),
        **kwargs,
    )


@pytest.mark.asyncio
async def test_watchlist_add_list_remove_and_persist_across_restart(tmp_path) -> None:
    db = await _db(tmp_path)
    catalog = InstrumentCatalog(db)
    await catalog.sync(_FixtureSource(CODES))
    await catalog.sync(_FixtureSource([c for c in CODES if c != "OLDX"]))
    try:
        async with AsyncClient(transport=ASGITransport(app=_app(db)), base_url="http://test") as client:
            assert (await client.get("/api/v1/watchlist")).json()["count"] == 0

            added = await client.put("/api/v1/watchlist/aapl.us")
            assert added.status_code == 200
            body = added.json()
            assert body["count"] == 1 and body["max_entries"] == 200
            assert body["items"][0]["symbol"] == "AAPL.US"
            assert body["items"][0]["name_en"] == "AAPL Corp"
            assert body["items"][0]["asset_class"] == "EQUITY"

            again = await client.put("/api/v1/watchlist/AAPL.US")
            assert again.status_code == 200 and again.json()["count"] == 1  # idempotent

            assert (await client.put("/api/v1/watchlist/MSFT.US")).json()["count"] == 2
            assert (await client.put("/api/v1/watchlist/ZZZZ.US")).status_code == 404  # not in catalog
            assert (await client.put("/api/v1/watchlist/OLDX.US")).status_code == 404  # inactive
            assert (await client.put("/api/v1/watchlist/not a symbol")).status_code == 404

            removed = await client.delete("/api/v1/watchlist/MSFT.US")
            assert removed.status_code == 200 and removed.json()["count"] == 1
            assert (await client.delete("/api/v1/watchlist/MSFT.US")).status_code == 404
    finally:
        await db.close()

    # New app + new DatabaseManager on the same file: entries survive a restart.
    db2 = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'watchlist.db'}")
    await db2.init_db()
    try:
        async with AsyncClient(transport=ASGITransport(app=_app(db2)), base_url="http://test") as client:
            listed = (await client.get("/api/v1/watchlist")).json()
            assert [i["symbol"] for i in listed["items"]] == ["AAPL.US"]
    finally:
        await db2.close()


@pytest.mark.asyncio
async def test_watchlist_cap_rejects_growth_with_422(tmp_path) -> None:
    db = await _db(tmp_path)
    catalog = InstrumentCatalog(db)
    await catalog.sync(_FixtureSource(CODES))
    try:
        store = WatchlistStore(db, max_entries=2)
        async with AsyncClient(transport=ASGITransport(app=_app(db, watchlist_store=store)), base_url="http://test") as client:
            assert (await client.put("/api/v1/watchlist/AAPL.US")).status_code == 200
            assert (await client.put("/api/v1/watchlist/MSFT.US")).status_code == 200
            full = await client.put("/api/v1/watchlist/NVDA.US")
            assert full.status_code == 422
            assert (await client.put("/api/v1/watchlist/AAPL.US")).status_code == 200  # existing entry still OK
            assert (await client.get("/api/v1/watchlist")).json()["count"] == 2
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_default_cap_is_200_entries(tmp_path) -> None:
    db = await _db(tmp_path)
    try:
        store = WatchlistStore(db)
        assert store.max_entries == 200
        for i in range(200):
            assert await store.add(f"T{i:03d}.US") is True
        from backend.storage.watchlist_store import WatchlistFullError

        with pytest.raises(WatchlistFullError):
            await store.add("EXTRA.US")
        assert len(await store.symbols()) == 200
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_watchlist_requires_auth_when_enabled(tmp_path) -> None:
    db = await _db(tmp_path)
    try:
        app = create_app(
            Settings(database_url="sqlite+aiosqlite:///:memory:", auth_enabled=True, auth_secret="s3cret-token-value"),
            db=db,
            market_store=ReadThroughStore(db, _RecordingProvider()),
            pipeline=IntelligencePipeline(db, []),
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/watchlist")).status_code == 401
            assert (await client.put("/api/v1/watchlist/AAPL.US")).status_code == 401
            assert (await client.delete("/api/v1/watchlist/AAPL.US")).status_code == 401
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_worker_cycle_covers_union_of_persisted_and_env_watchlist(tmp_path) -> None:
    db = await _db(tmp_path)
    try:
        store = WatchlistStore(db)
        await store.add("NVDA.US")
        await store.add("AAPL.US")
        provider = _RecordingProvider()
        collector = _QueryRecordingCollector()
        scheduler = WorkerScheduler(
            market_store=ReadThroughStore(db, provider),
            pipeline=IntelligencePipeline(db, [collector]),
            watchlist=["AAPL.US", "0700.HK"],
            watchlist_store=store,
        )
        report = await scheduler.run_once()
        assert report.cycle_symbols == ["AAPL.US", "0700.HK", "NVDA.US"]
        assert sorted(provider.symbols) == ["0700.HK", "AAPL.US", "NVDA.US"]
        assert sorted(q for q in collector.queries if q) == ["0700.HK", "AAPL.US", "NVDA.US"]
        assert report.watchlist_error is None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_worker_syncs_stale_catalog_and_isolates_sync_failure(tmp_path) -> None:
    class _FailingSource(BaseCatalogSource):
        listing_exchange = "HKEX"

        async def fetch_instruments(self):
            raise RuntimeError("upstream failed https://x/api?api_token=topsecret123")

    db = await _db(tmp_path)
    try:
        catalog = InstrumentCatalog(db)
        scheduler = WorkerScheduler(
            market_store=ReadThroughStore(db, _RecordingProvider()),
            pipeline=IntelligencePipeline(db, []),
            watchlist=["AAPL.US"],
            instrument_catalog=catalog,
            catalog_sources=[_FixtureSource(CODES), _FailingSource()],
        )
        report = await scheduler.run_once()
        assert report.catalog_synced == {"NASDAQ": 4}
        assert "HKEX" in report.catalog_errors
        assert "topsecret123" not in report.catalog_errors["HKEX"]
        assert report.symbols_refreshed == {"AAPL.US": 1}

        second = await scheduler.run_once()
        assert second.catalog_synced == {}  # fresh catalog is not re-synced within 24 h
    finally:
        await db.close()
