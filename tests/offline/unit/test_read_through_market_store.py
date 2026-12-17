"""Unit & adversarial tests for REQ-FH-005: ReadThroughStore multi-market caching."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from backend.core.models import OHLCVBar
from backend.providers.base import BaseMarketProvider
from backend.storage.database import DatabaseManager, OHLCVBarORM
from backend.storage.market_store import ReadThroughStore


class FakeMarketProvider(BaseMarketProvider):
    """Offline deterministic fake provider tracking every fetch call."""

    provider_id = "fake_market"

    def __init__(self, data: dict[str, list[OHLCVBar]]) -> None:
        self._data = data
        self.calls: list[tuple[str, date, date]] = []

    async def fetch_ohlcv(
        self, symbol: str, start_date: date, end_date: date
    ) -> list[OHLCVBar]:
        self.calls.append((symbol, start_date, end_date))
        bars = self._data.get(symbol, [])
        return [
            b
            for b in bars
            if start_date <= b.bar_timestamp.date() <= end_date
        ]


def _make_daily_bars(
    symbol: str,
    start: date,
    num_days: int,
    *,
    base_price: float = 100.0,
    source: str = "fake_market",
) -> list[OHLCVBar]:
    bars: list[OHLCVBar] = []
    for i in range(num_days):
        d = start + timedelta(days=i)
        ts = datetime(d.year, d.month, d.day, 21, 0, 0, tzinfo=timezone.utc)
        p = base_price + float(i)
        bars.append(
            OHLCVBar(
                symbol=symbol,
                bar_timestamp=ts,
                open=p,
                high=p + 2.0,
                low=p - 1.0,
                close=p + 1.0,
                adjusted_close=p + 1.0,
                volume=1000 + i * 100,
                source=source,
            )
        )
    return bars


async def _make_db() -> DatabaseManager:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    return db


async def test_first_fetch_populates_db_and_second_fetch_hits_cache() -> None:
    db = await _make_db()
    try:
        aapl_bars = _make_daily_bars("AAPL.US", date(2026, 1, 2), 3, base_price=180.0)
        provider = FakeMarketProvider({"AAPL.US": aapl_bars})
        store = ReadThroughStore(db, provider)

        first = await store.get_ohlcv("AAPL.US", date(2026, 1, 2), date(2026, 1, 4))
        assert len(first) == 3
        assert len(provider.calls) == 1

        second = await store.get_ohlcv("AAPL.US", date(2026, 1, 2), date(2026, 1, 4))
        assert second == first
        # Second fetch MUST hit local DB cache without calling external provider
        assert len(provider.calls) == 1
    finally:
        await db.close()


async def test_repeated_upserts_and_force_refresh_have_zero_duplicates() -> None:
    db = await _make_db()
    try:
        initial = _make_daily_bars("AAPL.US", date(2026, 1, 2), 2, base_price=180.0)
        updated = _make_daily_bars("AAPL.US", date(2026, 1, 2), 2, base_price=190.0)
        provider = FakeMarketProvider({"AAPL.US": updated})
        store = ReadThroughStore(db, provider)

        # Upsert batch containing internal duplicates
        inserted_1 = await store.upsert_bars([initial[0], initial[0], initial[1]])
        assert inserted_1 == 2

        # Upsert same timestamps again -> 0 new inserts, values updated in place
        inserted_2 = await store.upsert_bars(updated)
        assert inserted_2 == 0

        # Force refresh calls provider and upserts again without creating duplicates
        refreshed = await store.get_ohlcv(
            "AAPL.US", date(2026, 1, 2), date(2026, 1, 3), force_refresh=True
        )
        assert len(provider.calls) == 1
        assert len(refreshed) == 2
        assert refreshed[0].open == pytest.approx(190.0)

        async with db.session_factory() as session:
            total_rows = (
                await session.execute(select(func.count()).select_from(OHLCVBarORM))
            ).scalar_one()
        assert total_rows == 2
    finally:
        await db.close()


async def test_multi_market_us_hk_cn_canonical_symbols_isolated_and_cached() -> None:
    db = await _make_db()
    try:
        us_bars = _make_daily_bars("AAPL.US", date(2026, 2, 1), 2, base_price=200.0)
        hk_bars = _make_daily_bars("0700.HK", date(2026, 2, 1), 2, base_price=380.0)
        cn_bars = _make_daily_bars("600519.SHG", date(2026, 2, 1), 2, base_price=1550.0)

        provider = FakeMarketProvider(
            {
                "AAPL.US": us_bars,
                "0700.HK": hk_bars,
                "600519.SHG": cn_bars,
            }
        )
        store = ReadThroughStore(db, provider)

        res_us = await store.get_ohlcv(" aapl.us ", date(2026, 2, 1), date(2026, 2, 2))
        res_hk = await store.get_ohlcv("0700.hk", date(2026, 2, 1), date(2026, 2, 2))
        res_cn = await store.get_ohlcv("600519.SHG", date(2026, 2, 1), date(2026, 2, 2))

        assert [b.symbol for b in res_us] == ["AAPL.US", "AAPL.US"]
        assert [b.symbol for b in res_hk] == ["0700.HK", "0700.HK"]
        assert [b.symbol for b in res_cn] == ["600519.SHG", "600519.SHG"]
        assert len(provider.calls) == 3

        # Re-querying all three hits cache (zero new provider calls)
        assert await store.get_ohlcv("AAPL.US", date(2026, 2, 1), date(2026, 2, 2)) == res_us
        assert await store.get_ohlcv("0700.HK", date(2026, 2, 1), date(2026, 2, 2)) == res_hk
        assert await store.get_ohlcv("600519.SHG", date(2026, 2, 1), date(2026, 2, 2)) == res_cn
        assert len(provider.calls) == 3
    finally:
        await db.close()


async def test_invalid_date_range_and_invalid_symbol_rejected() -> None:
    db = await _make_db()
    try:
        provider = FakeMarketProvider({})
        store = ReadThroughStore(db, provider)

        with pytest.raises(ValueError, match="start_date"):
            await store.get_ohlcv("AAPL.US", date(2026, 3, 10), date(2026, 3, 1))

        with pytest.raises(ValueError, match="CanonicalSymbol"):
            await store.get_ohlcv("AAPL", date(2026, 3, 1), date(2026, 3, 10))

        assert provider.calls == []
    finally:
        await db.close()


async def test_partial_date_range_cache_miss_fetches_missing_dates() -> None:
    """Adversarial check: caching [Jan 5..6] must NOT cause a wider query [Jan 1..10]
    to silently return only 2 cached bars without fetching missing dates from provider.
    """
    db = await _make_db()
    try:
        ten_day_bars = _make_daily_bars("AAPL.US", date(2026, 1, 1), 10, base_price=150.0)
        provider = FakeMarketProvider({"AAPL.US": ten_day_bars})
        store = ReadThroughStore(db, provider)

        # Warm cache with narrow inner range [Jan 5, Jan 6]
        narrow = await store.get_ohlcv("AAPL.US", date(2026, 1, 5), date(2026, 1, 6))
        assert len(narrow) == 2
        assert len(provider.calls) == 1

        # Now request wider range [Jan 1, Jan 10]
        wide = await store.get_ohlcv("AAPL.US", date(2026, 1, 1), date(2026, 1, 10))
        assert len(wide) == 10, (
            f"Partial cache hit poisoned wider date range query: expected 10 bars, got {len(wide)}"
        )
        assert len(provider.calls) == 2
    finally:
        await db.close()
