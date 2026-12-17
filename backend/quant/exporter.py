"""Point-in-time Quant Dataset Exporter with strict look-ahead bias prevention (REQ-FH-001).

Enforces REQ-FH-001 deterministically in BOTH:
1. SQL WHERE predicates (`<= as_of_ts` in UTC)
2. Post-query invariant assertions (raises LookAheadViolationError if any record > as_of_ts)
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

import pandas as pd
from sqlalchemy import select

from backend.core.models import (
    CanonicalSymbol,
    CredibilityTier,
    IntelligenceItem,
    OHLCVBar,
    ensure_utc,
)
from backend.storage.database import (
    DatabaseManager,
    FundamentalSnapshotORM,
    IntelligenceItemORM,
    OHLCVBarORM,
)


class LookAheadViolationError(RuntimeError):
    """Fatal invariant error raised if any exported record exceeds as_of_ts."""


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class QuantExporter:
    """Exports point-in-time OHLCV, fundamentals, and intelligence datasets."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def export_ohlcv(
        self,
        symbol: str,
        *,
        as_of_ts: datetime,
        start_ts: datetime | None = None,
    ) -> list[OHLCVBar]:
        cutoff = ensure_utc(as_of_ts)
        start_utc = ensure_utc(start_ts) if start_ts is not None else None
        canonical = str(CanonicalSymbol.normalize(symbol))

        async with self.db.session_factory() as session:
            stmt = select(OHLCVBarORM).where(
                OHLCVBarORM.symbol == canonical,
                OHLCVBarORM.bar_timestamp <= cutoff,
            )
            if start_utc is not None:
                stmt = stmt.where(OHLCVBarORM.bar_timestamp >= start_utc)
            stmt = stmt.order_by(OHLCVBarORM.bar_timestamp.asc())
            rows = (await session.execute(stmt)).scalars().all()

        bars = [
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

        # Deterministic post-query invariant assertion (REQ-FH-001)
        for bar in bars:
            if bar.bar_timestamp > cutoff:
                raise LookAheadViolationError(
                    f"Look-ahead leak detected: bar_timestamp {bar.bar_timestamp} > as_of_ts {cutoff}"
                )
        return bars

    async def export_intelligence(
        self,
        *,
        as_of_ts: datetime,
        tiers: Sequence[CredibilityTier] | None = None,
        symbol: str | None = None,
    ) -> list[IntelligenceItem]:
        cutoff = ensure_utc(as_of_ts)
        canonical = str(CanonicalSymbol.normalize(symbol)) if symbol else None

        async with self.db.session_factory() as session:
            stmt = select(IntelligenceItemORM).where(
                IntelligenceItemORM.published_at <= cutoff,
            )
            if tiers:
                stmt = stmt.where(IntelligenceItemORM.credibility_tier.in_([t.value for t in tiers]))
            stmt = stmt.order_by(IntelligenceItemORM.published_at.asc())
            rows = (await session.execute(stmt)).scalars().all()

        items: list[IntelligenceItem] = []
        for r in rows:
            rel_symbols = json.loads(r.related_symbols_json or "[]")
            if canonical and canonical not in rel_symbols:
                continue
            item = IntelligenceItem(
                source_id=r.source_id,
                source_type=r.source_type,
                credibility_tier=CredibilityTier(r.credibility_tier),
                title=r.title,
                url=r.url,
                raw_text=r.raw_text,
                published_at=_as_utc(r.published_at),
                ingested_at=_as_utc(r.ingested_at),
                content_hash=r.content_hash,
                related_symbols=rel_symbols,
                category=r.category,
                sentiment_score=r.sentiment_score,
            )
            # Deterministic post-query invariant assertion (REQ-FH-001)
            if item.published_at > cutoff:
                raise LookAheadViolationError(
                    f"Look-ahead leak detected: published_at {item.published_at} > as_of_ts {cutoff}"
                )
            items.append(item)
        return items

    async def export_ohlcv_dataframe(
        self,
        symbol: str,
        *,
        as_of_ts: datetime,
        start_ts: datetime | None = None,
    ) -> pd.DataFrame:
        bars = await self.export_ohlcv(symbol, as_of_ts=as_of_ts, start_ts=start_ts)
        if not bars:
            return pd.DataFrame(
                columns=["symbol", "bar_timestamp", "open", "high", "low", "close", "adjusted_close", "volume", "source"]
            )
        return pd.DataFrame([b.model_dump() for b in bars])

    async def export_ohlcv_parquet(
        self,
        symbol: str,
        output_path: Path | str,
        *,
        as_of_ts: datetime,
        start_ts: datetime | None = None,
    ) -> Path:
        df = await self.export_ohlcv_dataframe(symbol, as_of_ts=as_of_ts, start_ts=start_ts)
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(target, index=False)
        return target
