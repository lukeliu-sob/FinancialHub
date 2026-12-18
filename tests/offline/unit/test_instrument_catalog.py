"""Offline tests for REQ-FH-020: NASDAQ Instrument Catalog completeness, idempotency, delisting."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
import pytest_asyncio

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


@pytest_asyncio.fixture
async def catalog(tmp_path):
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'catalog.db'}")
    await db.init_db()
    try:
        yield InstrumentCatalog(db)
    finally:
        await db.close()


def test_eodhd_type_mapping() -> None:
    assert map_eodhd_type("Common Stock") is AssetClass.EQUITY
    assert map_eodhd_type("Preferred Stock") is AssetClass.EQUITY
    assert map_eodhd_type("ETF") is AssetClass.ETF
    assert map_eodhd_type("Mutual Fund") is AssetClass.FUND
    assert map_eodhd_type("Warrant") is AssetClass.OTHER
    assert map_eodhd_type(None) is AssetClass.OTHER


@pytest.mark.asyncio
async def test_sync_loads_every_valid_nasdaq_row_and_only_nasdaq(catalog) -> None:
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
async def test_resync_is_idempotent_and_marks_delisted_inactive(catalog) -> None:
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
async def test_empty_source_never_wipes_catalog(catalog) -> None:
    await catalog.sync(_source(US_LIST))
    with pytest.raises(CatalogSyncError):
        await catalog.sync(_source([]))
    assert (await catalog.get("AAPL.US")).active is True


@pytest.mark.asyncio
async def test_missing_key_raises_and_staleness_tracks_sync(catalog) -> None:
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


HK_LIST = [
    {"Code": "0700", "Name": "Tencent Holdings Ltd", "Exchange": "HK", "Type": "Common Stock", "Currency": "HKD"},
    {"Code": "700", "Name": "Tencent Holdings Ltd", "Exchange": "HK", "Type": "Common Stock", "Currency": "HKD"},
    {"Code": "482", "Name": "Sandmartin International Holdings Ltd.", "Exchange": "HK", "Type": "Common Stock", "Currency": "HKD"},
    {"Code": "01876", "Name": "Budweiser Brewing Co APAC Ltd", "Exchange": "HK", "Type": "Common Stock", "Currency": "HKD"},
    {"Code": "80016", "Name": "Sun Hung Kai Properties Limited", "Exchange": "HK", "Type": "Common Stock", "Currency": "CNY"},
    {"Code": "0020-OL", "Name": "WHEELOCK", "Exchange": "HK", "Type": "Common Stock", "Currency": "HKD"},
    {"Code": "0P00011W8C", "Name": "Da Cheng China Balanced Fund", "Exchange": "HK", "Type": "FUND", "Currency": "HKD"},
]


def test_normalize_hk_code() -> None:
    from backend.providers.catalog.sources import normalize_hk_code

    assert normalize_hk_code("700") == "0700"
    assert normalize_hk_code("0700") == "0700"
    assert normalize_hk_code("00700") == "0700"
    assert normalize_hk_code("80016") == "80016"
    assert normalize_hk_code("0020-OL") is None
    assert normalize_hk_code("0p00011w8c") == "0P00011W8C"


@pytest.mark.asyncio
async def test_hkex_source_dedupes_codes_and_skips_legacy_rows(catalog) -> None:
    from backend.providers.catalog.sources import default_catalog_sources

    sources = {s.listing_exchange: s for s in default_catalog_sources("test-key")}
    # REQ-FH-025 adds INDX, REQ-FH-026 adds the static CME continuous futures list.
    assert list(sources) == ["NASDAQ", "HKEX", "SSE", "SZSE", "INDX", "CME"]
    hk = sources["HKEX"]
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json=HK_LIST)

    hk._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    report = await catalog.sync(hk)
    assert calls == ["/api/exchange-symbol-list/HK"]
    assert report.listing_exchange == "HKEX" and report.total == 5
    tencent = await catalog.get("0700.HK")
    assert tencent is not None and tencent.listing_exchange == "HKEX" and tencent.currency == "HKD"
    assert await catalog.get("700.HK") is None
    assert (await catalog.get("0482.HK")).name_en.startswith("Sandmartin")
    assert (await catalog.get("1876.HK")).name_en.startswith("Budweiser")
    assert await catalog.get("80016.HK") is not None
    assert (await catalog.get("0P00011W8C.HK")).asset_class is AssetClass.FUND
    assert [r.symbol for r in await catalog.search("tencent")] == ["0700.HK"]


@pytest.mark.asyncio
async def test_sse_and_szse_sources_keep_same_code_apart(catalog) -> None:
    from backend.providers.catalog.sources import default_catalog_sources

    sources = {s.listing_exchange: s for s in default_catalog_sources("test-key")}
    payloads = {
        "/api/exchange-symbol-list/SHG": [
            {"Code": "600519", "Name": "Kweichow Moutai Co Ltd", "Exchange": "SHG", "Type": "Common Stock", "Currency": "CNY"},
            {"Code": "000001", "Name": "SSE Composite Index", "Exchange": "SHG", "Type": "INDEX", "Currency": "CNY"},
        ],
        "/api/exchange-symbol-list/SHE": [
            {"Code": "000001", "Name": "Ping An Bank Co Ltd", "Exchange": "SHE", "Type": "Common Stock", "Currency": "CNY"},
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payloads[request.url.path])

    for key in ("SSE", "SZSE"):
        sources[key]._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await catalog.sync(sources["SSE"])
    await catalog.sync(sources["SZSE"])
    assert (await catalog.get("000001.SHG")).asset_class is AssetClass.INDEX
    assert (await catalog.get("000001.SHE")).name_en == "Ping An Bank Co Ltd"
    assert (await catalog.get("600519.SHG")).listing_exchange == "SSE"
    # A later SZSE sync never deactivates SSE rows that share a code.
    await catalog.sync(sources["SZSE"])
    assert (await catalog.get_active("000001.SHG")) is not None


INDX_LIST = [
    {"Code": "NDX", "Name": "NASDAQ 100", "Country": "USA", "Exchange": "INDX", "Currency": "USD", "Type": "INDEX"},
    {"Code": "IXIC", "Name": "NASDAQ Composite", "Country": "USA", "Exchange": "INDX", "Currency": "USD", "Type": "INDEX"},
    {"Code": "GSPC", "Name": "S&P 500 Index", "Country": "USA", "Exchange": "INDX", "Currency": "USD", "Type": "INDEX"},
    {"Code": "000906", "Name": "China Securities 800", "Country": "China", "Exchange": "INDX", "Currency": "CNY", "Type": "INDEX"},
]


@pytest.mark.asyncio
async def test_indx_source_loads_every_index_idempotently(catalog) -> None:
    """REQ-FH-025: every INDX row becomes '<CODE>.INDX' with Asset Class INDEX; re-sync adds no rows."""
    from backend.providers.catalog.sources import default_catalog_sources

    indx = {s.listing_exchange: s for s in default_catalog_sources("test-key")}["INDX"]
    calls: list[str] = []
    rows = list(INDX_LIST)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json=rows)

    indx._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    first = await catalog.sync(indx)
    assert calls == ["/api/exchange-symbol-list/INDX"]
    assert first.listing_exchange == "INDX" and first.total == len(INDX_LIST) == first.inserted
    for row in INDX_LIST:
        rec = await catalog.get(f"{row['Code']}.INDX")
        assert rec is not None and rec.asset_class is AssetClass.INDEX and rec.listing_exchange == "INDX"
    assert (await catalog.get("NDX.INDX")).name_en == "NASDAQ 100"

    second = await catalog.sync(indx)
    assert second.inserted == 0 and second.updated == len(INDX_LIST)
    assert len(await catalog.search("nasdaq")) == 2

    rows.pop()  # 000906 no longer listed
    third = await catalog.sync(indx)
    assert third.deactivated == 1
    assert await catalog.get_active("000906.INDX") is None
    assert (await catalog.get("000906.INDX")).active is False
