"""Offline tests for REQ-FH-020: NASDAQ Instrument Catalog completeness, idempotency, delisting."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from backend.core.models import AssetClass
from backend.providers.base import ProviderUnavailableError
from backend.providers.catalog.sources import EODHDExchangeCatalogSource, map_eodhd_type
from backend.storage.database import DatabaseManager
from backend.storage.instrument_catalog import CatalogSyncError, InstrumentCatalog

US_LIST = [
    {"Code": "AAPL", "Name": "Apple Inc", "Exchange": "NASDAQ", "Type": "Common Stock", "Currency": "USD"},
    {"Code": "QQQ", "Name": "Invesco QQQ Trust", "Exchange": "NASDAQ", "Type": "ETF", "Currency": "USD"},
    {"Code": "AACIU", "Name": "Armada Acquisition Corp. III Units", "Exchange": "NASDAQ", "Type": "Unit", "Currency": "USD"},
    {"Code": "XYZPR", "Name": "XYZ Preferred", "Exchange": "NASDAQ", "Type": "Preferred Stock", "Currency": "USD"},
    {"Code": "OFUND", "Name": "Open Fund", "Exchange": "NASDAQ", "Type": "FUND", "Currency": "USD"},
    {"Code": "IBM", "Name": "International Business Machines", "Exchange": "NYSE", "Type": "Common Stock", "Currency": "USD"},
    {"Code": "VFIAX", "Name": "Vanguard 500 Index Admiral", "Exchange": "NMFQS", "Type": "FUND", "Currency": "USD"},
    {"Code": "BAD CODE!", "Name": "Malformed", "Exchange": "NASDAQ", "Type": "Common Stock", "Currency": "USD"},
]


def _source(rows: list[dict], calls: list[str] | None = None) -> EODHDExchangeCatalogSource:
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request.url.path)
        return httpx.Response(200, json=rows)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return EODHDExchangeCatalogSource("test-key", client=client)


async def _catalog(tmp_path) -> InstrumentCatalog:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'catalog.db'}")
    await db.init_db()
    return InstrumentCatalog(db)


def test_eodhd_type_mapping() -> None:
    assert map_eodhd_type("Common Stock") is AssetClass.EQUITY
    assert map_eodhd_type("Preferred Stock") is AssetClass.EQUITY
    assert map_eodhd_type("ETF") is AssetClass.ETF
    assert map_eodhd_type("Mutual Fund") is AssetClass.FUND
    assert map_eodhd_type("Warrant") is AssetClass.OTHER
    assert map_eodhd_type(None) is AssetClass.OTHER


@pytest.mark.asyncio
async def test_sync_loads_every_valid_nasdaq_row_and_only_nasdaq(tmp_path) -> None:
    catalog = await _catalog(tmp_path)
    calls: list[str] = []
    report = await catalog.sync(_source(US_LIST, calls))

    nasdaq_valid = [r for r in US_LIST if r["Exchange"] == "NASDAQ" and r["Code"] != "BAD CODE!"]
    assert calls == ["/api/exchange-symbol-list/US"]
    assert report.listing_exchange == "NASDAQ"
    assert report.total == len(nasdaq_valid) == 5
    assert report.inserted == 5

    aapl = await catalog.get("AAPL.US")
    assert aapl is not None and aapl.asset_class is AssetClass.EQUITY and aapl.listing_exchange == "NASDAQ"
    assert aapl.name_en == "Apple Inc" and aapl.currency == "USD" and aapl.last_synced_at is not None
    assert (await catalog.get("QQQ.US")).asset_class is AssetClass.ETF
    assert (await catalog.get("AACIU.US")).asset_class is AssetClass.OTHER
    assert await catalog.get("IBM.US") is None
    assert await catalog.get("VFIAX.US") is None


@pytest.mark.asyncio
async def test_resync_is_idempotent_and_marks_delisted_inactive(tmp_path) -> None:
    catalog = await _catalog(tmp_path)
    await catalog.sync(_source(US_LIST))
    second = await catalog.sync(_source(US_LIST))
    assert second.inserted == 0 and second.updated == 5 and second.deactivated == 0
    assert len(await catalog.get_many(["AAPL.US", "QQQ.US", "AACIU.US", "XYZPR.US", "OFUND.US"])) == 5

    without_qqq = [r for r in US_LIST if r["Code"] != "QQQ"]
    third = await catalog.sync(_source(without_qqq))
    assert third.deactivated == 1
    qqq = await catalog.get("QQQ.US")
    assert qqq is not None and qqq.active is False
    assert await catalog.get_active("QQQ.US") is None
    assert await catalog.get_active("AAPL.US") is not None

    relisted = await catalog.sync(_source(US_LIST))
    assert relisted.deactivated == 0
    assert (await catalog.get("QQQ.US")).active is True


@pytest.mark.asyncio
async def test_empty_source_never_wipes_catalog(tmp_path) -> None:
    catalog = await _catalog(tmp_path)
    await catalog.sync(_source(US_LIST))
    with pytest.raises(CatalogSyncError):
        await catalog.sync(_source([]))
    assert (await catalog.get("AAPL.US")).active is True


@pytest.mark.asyncio
async def test_missing_key_raises_and_staleness_tracks_sync(tmp_path) -> None:
    catalog = await _catalog(tmp_path)
    with pytest.raises(ProviderUnavailableError):
        await EODHDExchangeCatalogSource("").fetch_instruments()
    assert await catalog.is_stale("NASDAQ", timedelta(hours=24)) is True
    await catalog.sync(_source(US_LIST))
    assert await catalog.is_stale("NASDAQ", timedelta(hours=24)) is False
    assert await catalog.is_stale("HKEX", timedelta(hours=24)) is True


@pytest.mark.asyncio
async def test_catalog_sync_cli_never_logs_request_urls(monkeypatch, tmp_path) -> None:
    import logging

    import backend.worker.catalog_sync as catalog_sync
    from backend.core.config import Settings

    monkeypatch.setattr(
        catalog_sync.Settings,
        "from_env",
        classmethod(lambda cls, env_file=None: Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'cli.db'}")),
    )
    logging.getLogger("httpx").setLevel(logging.NOTSET)
    rc = await catalog_sync._main()
    assert rc == 1  # no EODHD key configured
    # REQ-FH-012: httpx INFO lines contain full URLs with api_token, so they must be suppressed.
    assert logging.getLogger("httpx").level == logging.WARNING
