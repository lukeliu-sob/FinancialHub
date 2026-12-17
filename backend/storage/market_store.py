"""Read-Through Persistence store for multi-market OHLCVBar history (REQ-FH-005)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.models import CanonicalSymbol, OHLCVBar
from backend.providers.base import BaseMarketProvider
from backend.storage.database import (
    DatabaseManager,
    MarketFetchCoverageORM,
    OHLCVBarORM,
)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _merge_intervals(intervals: list[tuple[date, date]]) -> list[tuple[date, date]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda x: (x[0], x[1]))
    merged: list[tuple[date, date]] = [ordered[0]]
    for s, e in ordered[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e + timedelta(days=1):
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


class ReadThroughStore:
    """Serves cached OHLCVBar rows from local DB and fetches/persists missing date ranges."""

    def __init__(self, db: DatabaseManager, provider: BaseMarketProvider) -> None:
        self.db = db
        self.provider = provider

    async def get_ohlcv(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        *,
        force_refresh: bool = False,
    ) -> list[OHLCVBar]:
        if start_date > end_date:
            raise ValueError("start_date must be <= end_date.")

        canonical = str(CanonicalSymbol.normalize(symbol))
        start_dt = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
        end_dt = datetime.combine(end_date, time.max, tzinfo=timezone.utc)

        if not force_refresh and await self._is_range_covered(canonical, start_date, end_date):
            return await self._load_cached_bars(canonical, start_dt, end_dt)

        fetched = await self.provider.fetch_ohlcv(canonical, start_date, end_date)
        if fetched:
            await self.upsert_bars(fetched)
        await self._record_coverage(canonical, start_date, end_date)

        return await self._load_cached_bars(canonical, start_dt, end_dt)

    async def _is_range_covered(self, symbol: str, start_date: date, end_date: date) -> bool:
        async with self.db.session_factory() as session:
            stmt = select(MarketFetchCoverageORM).where(MarketFetchCoverageORM.symbol == symbol)
            rows = (await session.execute(stmt)).scalars().all()
            if not rows:
                return False
            merged = _merge_intervals([(r.start_date, r.end_date) for r in rows])
            return any(s <= start_date and e >= end_date for s, e in merged)

    async def _record_coverage(self, symbol: str, start_date: date, end_date: date) -> None:
        async with self.db.session_factory() as session:
            session.add(
                MarketFetchCoverageORM(
                    symbol=symbol,
                    start_date=start_date,
                    end_date=end_date,
                )
            )
            await session.commit()

    async def upsert_bars(self, bars: Sequence[OHLCVBar]) -> int:
        """Persist OHLCVBar rows idempotently with zero duplicate (symbol, bar_timestamp) rows."""
        if not bars:
            return 0

        deduped: dict[tuple[str, datetime], OHLCVBar] = {}
        for bar in bars:
            deduped[(bar.symbol, _as_utc(bar.bar_timestamp))] = bar

        inserted = 0
        async with self.db.session_factory() as session:
            for (sym, ts), bar in deduped.items():
                existing = await self._find_existing(session, sym, ts)
                if existing is not None:
                    existing.open = bar.open
                    existing.high = bar.high
                    existing.low = bar.low
                    existing.close = bar.close
                    existing.adjusted_close = bar.adjusted_close
                    existing.volume = bar.volume
                    existing.source = bar.source
                else:
                    session.add(
                        OHLCVBarORM(
                            symbol=bar.symbol,
                            bar_timestamp=ts,
                            open=bar.open,
                            high=bar.high,
                            low=bar.low,
                            close=bar.close,
                            adjusted_close=bar.adjusted_close,
                            volume=bar.volume,
                            source=bar.source,
                        )
                    )
                    inserted += 1
            await session.commit()
        return inserted

    async def _find_existing(
        self, session: AsyncSession, symbol: str, ts: datetime
    ) -> OHLCVBarORM | None:
        stmt = select(OHLCVBarORM).where(
            OHLCVBarORM.symbol == symbol,
            OHLCVBarORM.bar_timestamp == ts,
        )
        res = await session.execute(stmt)
        return res.scalar_one_or_none()

    async def _load_cached_bars(
        self, symbol: str, start_dt: datetime, end_dt: datetime
    ) -> list[OHLCVBar]:
        async with self.db.session_factory() as session:
            stmt = (
                select(OHLCVBarORM)
                .where(
                    OHLCVBarORM.symbol == symbol,
                    OHLCVBarORM.bar_timestamp >= start_dt,
                    OHLCVBarORM.bar_timestamp <= end_dt,
                )
                .order_by(OHLCVBarORM.bar_timestamp.asc())
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [
                OHLCVBar(
                    symbol=r.symbol,
                    bar_timestamp=_as_utc(r.bar_timestamp),
                    open=r.open,
                    high=r.high,
                    low=r.low,
                    close=r.close,
                    adjusted_close=r.adjusted_close,
                    volume=r.volume,
                    source=r.source,
                )
                for r in rows
            ]
