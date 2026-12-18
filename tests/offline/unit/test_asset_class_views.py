"""Offline tests for M4.3 asset classes (REQ-FH-025, REQ-FH-026, REQ-FH-027)."""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio

from backend.ai.gateway import LLMGateway
from backend.api.app import create_app
from backend.api.view_models import build_market_view
from backend.core.config import Settings
from backend.core.futures import front_quarterly_contract, roll_date, third_friday
from backend.core.models import AssetClass, OHLCVBar
from backend.providers.base import BaseMarketProvider, ProviderUnavailableError
from backend.providers.catalog.sources import default_catalog_sources
from backend.providers.market.registry import (
    AKShareFuturesMarketProvider,
    ExchangeRoutingMarketProvider,
)
from backend.storage.database import DatabaseManager
from backend.storage.instrument_catalog import InstrumentCatalog
from backend.storage.market_store import ReadThroughStore

TODAY = date(2026, 12, 18)


def _bars(symbol: str, closes: list[float], start: date = date(2025, 1, 1)) -> list[OHLCVBar]:
    out = []
    for idx, close in enumerate(closes):
        day = start + timedelta(days=idx)
        out.append(
            OHLCVBar(
                symbol=symbol,
                bar_timestamp=datetime(day.year, day.month, day.day, tzinfo=timezone.utc),
                open=close,
                high=close + 1.0,
                low=max(close - 1.0, 0.0),
                close=close,
                adjusted_close=close,
                volume=0,
                source="fixture",
            )
        )
    return out


class _CountingProvider(BaseMarketProvider):
    def __init__(self, provider_id: str) -> None:
        self.provider_id = provider_id
        self.calls: list[str] = []

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        self.calls.append(symbol)
        return _bars(symbol, [100.0 + i for i in range(5)], start=start_date)


NQ_FRAME = [
    {"date": "2026-12-15", "open": 25900.0, "high": 26100.0, "low": 25800.0, "close": 26000.0, "volume": 0},
    {"date": "2026-12-16", "open": 26054.75, "high": 26646.25, "low": 25811.5, "close": 26562.25, "volume": 0},
    {"date": "2026-12-17", "open": 26588.5, "high": 27724.25, "low": 26500.5, "close": 27542.75, "volume": 12},
    {"date": "2026-12-18", "open": 27539.5, "high": 27547.0, "low": 27407.75, "close": 27494.0, "volume": 0},
    {"date": "bad-row", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 0},
]


# ----------------------------------------------------------------- REQ-FH-027 roll calendar


def test_third_friday_and_roll_date() -> None:
    assert third_friday(2026, 12) == date(2026, 12, 18)
    assert third_friday(2027, 3) == date(2027, 3, 19)
    assert third_friday(2028, 3) == date(2028, 3, 17)
    assert third_friday(2027, 10) == date(2027, 10, 15)  # 15th itself is a Friday
    assert roll_date(2027, 3) == date(2027, 3, 11)
    assert roll_date(2026, 12) == date(2026, 12, 10)


@pytest.mark.parametrize(
    ("as_of", "code", "roll"),
    [
        (date(2026, 12, 9), "NQZ26", date(2026, 12, 10)),   # day before the Roll Date
        (date(2026, 12, 10), "NQH27", date(2027, 3, 11)),   # on the Roll Date: next contract
        (date(2026, 12, 18), "NQH27", date(2027, 3, 11)),
        (date(2027, 3, 10), "NQH27", date(2027, 3, 11)),
        (date(2027, 3, 11), "NQM27", date(2027, 6, 10)),
        (date(2027, 12, 31), "NQH28", date(2028, 3, 9)),    # year end rolls into next year
    ],
)
def test_front_quarterly_contract(as_of: date, code: str, roll: date) -> None:
    front = front_quarterly_contract("nq", as_of)
    assert front.code == code
    assert front.roll_date == roll
    assert front.expiry - front.roll_date == timedelta(days=8)
    assert front.roll_date > as_of


# ----------------------------------------------------------------- REQ-FH-027 Beginner cards


def _keys(view) -> list[str]:
    return [c.key for c in view.health_cards]


def test_index_view_has_trend_volatility_and_52_week_cards_only() -> None:
    closes = [100.0 + i for i in range(300)]
    closes[40] = 500.0  # outside the last 252 bars (indices 48..299): must be ignored
    closes[200] = 450.0  # highest close inside the 252-bar window
    view = build_market_view("NDX.INDX", _bars("NDX.INDX", closes), [], asset_class=AssetClass.INDEX)

    assert view.asset_class is AssetClass.INDEX
    assert _keys(view) == ["trend", "risk", "high_52w"]
    card = {c.key: c for c in view.health_cards}["high_52w"]
    latest = closes[-1]  # 399.0
    expected = (450.0 - latest) / 450.0 * 100.0  # 11.333...
    assert card.value_display == f"{expected:.1f}% below 52-week high" == "11.3% below 52-week high"
    assert card.status == "watch"


def test_index_view_with_short_history_reports_insufficient_history() -> None:
    view = build_market_view("IXIC.INDX", _bars("IXIC.INDX", [100.0 + i for i in range(60)]), [], asset_class=AssetClass.INDEX)
    card = {c.key: c for c in view.health_cards}["high_52w"]
    assert card.value_display == "Insufficient history" and card.status == "neutral"
    assert "momentum" not in _keys(view) and "valuation" not in _keys(view)


def test_future_view_adds_contract_card_from_latest_bar_date() -> None:
    closes = [100.0 + i for i in range(260)]
    bars = _bars("NQ.CME", closes, start=TODAY - timedelta(days=len(closes)))  # latest bar 2026-12-17
    view = build_market_view("NQ.CME", bars, [], asset_class=AssetClass.FUTURE)

    assert view.asset_class is AssetClass.FUTURE
    assert _keys(view) == ["trend", "risk", "high_52w", "contract"]
    contract = {c.key: c for c in view.health_cards}["contract"]
    assert contract.value_display == "NQH27, rolls 2027-03-11"
    assert {c.key: c for c in view.health_cards}["high_52w"].value_display == "At 52-week high"


def test_equity_view_keeps_existing_cards() -> None:
    bars = _bars("AAPL.US", [100.0 + i * 0.5 for i in range(30)])
    plain = build_market_view("AAPL.US", bars, [])
    equity = build_market_view("AAPL.US", bars, [], asset_class=AssetClass.EQUITY)
    assert _keys(equity) == _keys(plain)
    assert "momentum" in _keys(equity)
    assert "high_52w" not in _keys(equity) and "contract" not in _keys(equity)


# ----------------------------------------------------------------- REQ-FH-026 futures provider and routing


@pytest.mark.asyncio
async def test_akshare_futures_provider_maps_frame_and_drops_todays_bar() -> None:
    requested: list[str] = []

    def fetch(code: str):
        requested.append(code)
        return NQ_FRAME

    provider = AKShareFuturesMarketProvider(fetch_frame=fetch, today_utc=lambda: TODAY)
    bars = await provider.fetch_ohlcv("nq.cme", date(2026, 12, 16), date(2026, 12, 31))

    assert requested == ["NQ"]
    assert [b.bar_timestamp.date() for b in bars] == [date(2026, 12, 16), date(2026, 12, 17)]
    assert all(b.adjusted_close == b.close for b in bars)
    assert all(b.bar_timestamp.date() < TODAY for b in bars)
    assert bars[-1].volume == 12 and bars[-1].symbol == "NQ.CME" and bars[-1].source == "akshare_futures"


@pytest.mark.asyncio
async def test_akshare_futures_provider_rejects_unknown_roots_and_wraps_errors() -> None:
    provider = AKShareFuturesMarketProvider(fetch_frame=lambda code: NQ_FRAME, today_utc=lambda: TODAY)
    with pytest.raises(ProviderUnavailableError):
        await provider.fetch_ohlcv("AAPL.US", TODAY, TODAY)
    with pytest.raises(ProviderUnavailableError):
        await provider.fetch_ohlcv("ZZ.CME", TODAY, TODAY)

    def broken(code: str):
        raise ConnectionError("upstream down")

    failing = AKShareFuturesMarketProvider(fetch_frame=broken, today_utc=lambda: TODAY)
    with pytest.raises(ProviderUnavailableError, match="ConnectionError"):
        await failing.fetch_ohlcv("NQ.CME", TODAY - timedelta(days=5), TODAY)


@pytest.mark.asyncio
async def test_missing_akshare_package_fails_only_cme_symbols(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "akshare", None)  # import akshare -> ImportError
    eodhd = _CountingProvider("eodhd")
    router = ExchangeRoutingMarketProvider(eodhd, {"CME": AKShareFuturesMarketProvider(today_utc=lambda: TODAY)})

    with pytest.raises(ProviderUnavailableError, match="akshare package is not installed"):
        await router.fetch_ohlcv("NQ.CME", TODAY - timedelta(days=5), TODAY)
    bars = await router.fetch_ohlcv("AAPL.US", TODAY - timedelta(days=5), TODAY)
    assert len(bars) == 5 and eodhd.calls == ["AAPL.US"]


@pytest_asyncio.fixture
async def db(tmp_path):
    manager = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'm43.db'}")
    await manager.init_db()
    try:
        yield manager
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_routing_read_through_isolates_providers_and_caches(db) -> None:
    eodhd = _CountingProvider("eodhd")
    ak_calls: list[str] = []

    def fetch(code: str):
        ak_calls.append(code)
        return NQ_FRAME

    router = ExchangeRoutingMarketProvider(
        eodhd, {"CME": AKShareFuturesMarketProvider(fetch_frame=fetch, today_utc=lambda: TODAY)}
    )
    store = ReadThroughStore(db, router)

    nq = await store.get_ohlcv("NQ.CME", date(2026, 12, 1), TODAY)
    assert [b.bar_timestamp.date() for b in nq] == [date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)]
    assert all(b.adjusted_close == b.close for b in nq)
    assert ak_calls == ["NQ"] and eodhd.calls == []  # 0 EODHD calls for NQ.CME

    first = await store.get_ohlcv("NDX.INDX", date(2026, 12, 1), date(2026, 12, 5))
    second = await store.get_ohlcv("NDX.INDX", date(2026, 12, 1), date(2026, 12, 5))
    assert len(first) == len(second) == 5
    assert eodhd.calls == ["NDX.INDX"]  # second request served from the cache (REQ-FH-025)
    assert ak_calls == ["NQ"]  # 0 AKShare calls for non-CME symbols


# ----------------------------------------------------------------- REQ-FH-026 catalog entry


@pytest.mark.asyncio
async def test_static_cme_source_registers_nq_continuous_future(db) -> None:
    catalog = InstrumentCatalog(db)
    without_key = default_catalog_sources("")
    assert [s.listing_exchange for s in without_key] == ["CME"]

    report = await catalog.sync(without_key[0])
    again = await catalog.sync(without_key[0])
    assert report.inserted == 1 and again.inserted == 0
    nq = await catalog.get_active("NQ.CME")
    assert nq is not None
    assert (nq.asset_class, nq.listing_exchange, nq.currency) == (AssetClass.FUTURE, "CME", "USD")
    assert [r.symbol for r in await catalog.search("nasdaq-100 e-mini")] == ["NQ.CME"]


# ----------------------------------------------------------------- API wiring


class _NoLLMGateway(LLMGateway):
    calls = 0

    async def analyze_with_guardrails(self, *args, **kwargs):  # pragma: no cover - must never run
        type(self).calls += 1
        raise AssertionError("LLM Gateway must not be called for market views")

    async def _post_chat_completions(self, *args, **kwargs):  # pragma: no cover - must never run
        type(self).calls += 1
        raise AssertionError("LLM Gateway must not be called for market views")


@pytest.mark.asyncio
async def test_market_route_uses_catalog_asset_class_and_long_window(tmp_path, db) -> None:
    catalog = InstrumentCatalog(db)
    await catalog.sync(default_catalog_sources("")[0])

    windows: list[tuple[date, date]] = []

    class _WindowProvider(BaseMarketProvider):
        provider_id = "fixture"

        async def fetch_ohlcv(self, symbol, start_date, end_date):
            windows.append((start_date, end_date))
            return _bars(symbol, [100.0 + i for i in range(260)], start=end_date - timedelta(days=261))

    gateway = _NoLLMGateway(enabled=False)
    app = create_app(
        Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'm43.db'}", auth_enabled=False, llm_enabled=False),
        db=db,
        market_store=ReadThroughStore(db, _WindowProvider()),
        instrument_catalog=catalog,
        llm_gateway=gateway,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        fut = await client.get("/api/v1/market/NQ.CME")
        eq = await client.get("/api/v1/market/AAPL.US")

    assert fut.status_code == 200 and eq.status_code == 200
    body = fut.json()
    assert body["asset_class"] == "FUTURE"
    assert [c["key"] for c in body["health_cards"]] == ["trend", "risk", "high_52w", "contract"]
    assert eq.json()["asset_class"] is None
    assert _NoLLMGateway.calls == 0
    (fut_start, fut_end), (eq_start, eq_end) = windows
    assert (fut_end - fut_start).days == 400 and (eq_end - eq_start).days == 90
