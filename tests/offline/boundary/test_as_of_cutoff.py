"""Boundary & adversarial tests for REQ-FH-001: As-Of Timestamp cutoff in QuantExporter."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from backend.core.models import CredibilityTier, OHLCVBar
from backend.quant.exporter import QuantExporter
from backend.storage.database import DatabaseManager, IntelligenceItemORM, OHLCVBarORM


async def _make_db() -> DatabaseManager:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    return db


async def _insert_ohlcv(db: DatabaseManager, rows: list[OHLCVBarORM]) -> None:
    async with db.session_factory() as session:
        session.add_all(rows)
        await session.commit()


async def _insert_intel(db: DatabaseManager, rows: list[IntelligenceItemORM]) -> None:
    async with db.session_factory() as session:
        session.add_all(rows)
        await session.commit()


async def test_ohlcv_as_of_boundary_minus_1s_exact_0s_plus_1s() -> None:
    db = await _make_db()
    try:
        t0 = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        t_minus = t0 - timedelta(seconds=1)
        t_plus = t0 + timedelta(seconds=1)

        await _insert_ohlcv(
            db,
            [
                OHLCVBarORM(
                    symbol="AAPL.US",
                    bar_timestamp=t_minus,
                    open=100.0,
                    high=101.0,
                    low=99.0,
                    close=100.5,
                    adjusted_close=100.5,
                    volume=1000,
                    source="test",
                ),
                OHLCVBarORM(
                    symbol="AAPL.US",
                    bar_timestamp=t0,
                    open=100.5,
                    high=102.0,
                    low=100.0,
                    close=101.5,
                    adjusted_close=101.5,
                    volume=2000,
                    source="test",
                ),
                OHLCVBarORM(
                    symbol="AAPL.US",
                    bar_timestamp=t_plus,
                    open=101.5,
                    high=105.0,
                    low=101.0,
                    close=104.0,
                    adjusted_close=104.0,
                    volume=3000,
                    source="test",
                ),
            ],
        )

        exporter = QuantExporter(db)

        bars_at_t0 = await exporter.export_ohlcv("AAPL.US", as_of_ts=t0)
        assert [b.bar_timestamp for b in bars_at_t0] == [t_minus, t0]
        assert all(b.bar_timestamp <= t0 for b in bars_at_t0)

        bars_at_minus = await exporter.export_ohlcv("AAPL.US", as_of_ts=t_minus)
        assert [b.bar_timestamp for b in bars_at_minus] == [t_minus]

        bars_at_plus = await exporter.export_ohlcv("AAPL.US", as_of_ts=t_plus)
        assert [b.bar_timestamp for b in bars_at_plus] == [t_minus, t0, t_plus]
    finally:
        await db.close()


async def test_ohlcv_as_of_non_utc_timezone_offset_normalized() -> None:
    db = await _make_db()
    try:
        t0_utc = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        t_minus = t0_utc - timedelta(seconds=1)
        t_plus = t0_utc + timedelta(seconds=1)

        await _insert_ohlcv(
            db,
            [
                OHLCVBarORM(
                    symbol="0700.HK",
                    bar_timestamp=ts,
                    open=350.0,
                    high=355.0,
                    low=348.0,
                    close=352.0,
                    adjusted_close=352.0,
                    volume=500,
                    source="test",
                )
                for ts in (t_minus, t0_utc, t_plus)
            ],
        )

        exporter = QuantExporter(db)
        tz_plus_8 = timezone(timedelta(hours=8))
        tz_minus_4 = timezone(timedelta(hours=-4))

        # 20:00:00+08:00 == 12:00:00Z, 08:00:00-04:00 == 12:00:00Z
        as_of_hk = datetime(2026, 6, 15, 20, 0, 0, tzinfo=tz_plus_8)
        as_of_ny = datetime(2026, 6, 15, 8, 0, 0, tzinfo=tz_minus_4)

        bars_hk = await exporter.export_ohlcv("0700.HK", as_of_ts=as_of_hk)
        bars_ny = await exporter.export_ohlcv("0700.HK", as_of_ts=as_of_ny)

        assert [b.bar_timestamp for b in bars_hk] == [t_minus, t0_utc]
        assert [b.bar_timestamp for b in bars_ny] == [t_minus, t0_utc]
    finally:
        await db.close()


async def test_intelligence_as_of_boundary_and_filters() -> None:
    db = await _make_db()
    try:
        t0 = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        t_minus = t0 - timedelta(seconds=1)
        t_plus = t0 + timedelta(seconds=1)

        await _insert_intel(
            db,
            [
                IntelligenceItemORM(
                    source_id="sec_edgar",
                    source_type="official_rss",
                    credibility_tier=CredibilityTier.T1_OFFICIAL.value,
                    title="Before cutoff",
                    raw_text="Filing before cutoff",
                    published_at=t_minus,
                    ingested_at=t_minus,
                    content_hash="hash_minus",
                    related_symbols_json=json.dumps(["AAPL.US"]),
                ),
                IntelligenceItemORM(
                    source_id="reuters",
                    source_type="rss",
                    credibility_tier=CredibilityTier.T2_MEDIA.value,
                    title="Exact cutoff",
                    raw_text="Article at cutoff",
                    published_at=t0,
                    ingested_at=t0,
                    content_hash="hash_zero",
                    related_symbols_json=json.dumps(["AAPL.US"]),
                ),
                IntelligenceItemORM(
                    source_id="sec_edgar",
                    source_type="official_rss",
                    credibility_tier=CredibilityTier.T1_OFFICIAL.value,
                    title="Future leak",
                    raw_text="Filing after cutoff",
                    published_at=t_plus,
                    ingested_at=t_plus,
                    content_hash="hash_plus",
                    related_symbols_json=json.dumps(["AAPL.US"]),
                ),
            ],
        )

        exporter = QuantExporter(db)
        all_items = await exporter.export_intelligence(as_of_ts=t0, symbol="aapl.us")
        assert [i.title for i in all_items] == ["Before cutoff", "Exact cutoff"]
        assert all(i.published_at <= t0 for i in all_items)

        t1_only = await exporter.export_intelligence(
            as_of_ts=t0, tiers=[CredibilityTier.T1_OFFICIAL]
        )
        assert [i.title for i in t1_only] == ["Before cutoff"]
    finally:
        await db.close()


async def test_naive_datetime_rejected_in_exporter() -> None:
    db = await _make_db()
    try:
        exporter = QuantExporter(db)
        naive_dt = datetime(2026, 6, 15, 12, 0, 0)
        aware_dt = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)

        with pytest.raises(ValueError, match="timezone-aware"):
            await exporter.export_ohlcv("AAPL.US", as_of_ts=naive_dt)

        with pytest.raises(ValueError, match="timezone-aware"):
            await exporter.export_ohlcv("AAPL.US", as_of_ts=aware_dt, start_ts=naive_dt)

        with pytest.raises(ValueError, match="timezone-aware"):
            await exporter.export_intelligence(as_of_ts=naive_dt)
    finally:
        await db.close()


async def test_parquet_export_fidelity_and_empty_dataset(tmp_path: Path) -> None:
    db = await _make_db()
    try:
        t0 = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        t_minus = t0 - timedelta(seconds=1)
        t_plus = t0 + timedelta(seconds=1)

        await _insert_ohlcv(
            db,
            [
                OHLCVBarORM(
                    symbol="600519.SHG",
                    bar_timestamp=t_minus,
                    open=1500.0,
                    high=1510.0,
                    low=1495.0,
                    close=1505.25,
                    adjusted_close=1505.25,
                    volume=123456,
                    source="akshare",
                ),
                OHLCVBarORM(
                    symbol="600519.SHG",
                    bar_timestamp=t_plus,
                    open=1505.25,
                    high=1600.0,
                    low=1500.0,
                    close=1599.0,
                    adjusted_close=1599.0,
                    volume=999999,
                    source="akshare",
                ),
            ],
        )

        exporter = QuantExporter(db)
        out_path = tmp_path / "exports" / "moutai.parquet"
        written = await exporter.export_ohlcv_parquet("600519.SHG", out_path, as_of_ts=t0)
        assert written == out_path
        assert out_path.exists()

        df = pd.read_parquet(out_path)
        assert len(df) == 1
        assert df.loc[0, "symbol"] == "600519.SHG"
        assert float(df.loc[0, "adjusted_close"]) == pytest.approx(1505.25)
        assert int(df.loc[0, "volume"]) == 123456
        assert pd.Timestamp(df.loc[0, "bar_timestamp"]).to_pydatetime() == t_minus

        # Empty export before any bars
        empty_path = tmp_path / "exports" / "empty.parquet"
        await exporter.export_ohlcv_parquet(
            "600519.SHG", empty_path, as_of_ts=t_minus - timedelta(days=1)
        )
        df_empty = pd.read_parquet(empty_path)
        assert len(df_empty) == 0
        assert set(df_empty.columns) == {
            "symbol",
            "bar_timestamp",
            "open",
            "high",
            "low",
            "close",
            "adjusted_close",
            "volume",
            "source",
        }
    finally:
        await db.close()


async def test_sqlite_non_utc_orm_insert_does_not_leak_future_record() -> None:
    """Adversarial SQLite timezone test: a future record inserted with negative tz offset (-08:00)
    whose wall-clock time is earlier than UTC as_of_ts must NEVER leak through SQLite comparison.
    """
    db = await _make_db()
    try:
        as_of_utc = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        tz_minus_8 = timezone(timedelta(hours=-8))
        # 04:00:01-08:00 == 12:00:01 UTC (1 second AFTER as_of_utc -> MUST NOT be returned!)
        future_in_minus_8 = datetime(2026, 6, 15, 4, 0, 1, tzinfo=tz_minus_8)
        assert future_in_minus_8.astimezone(timezone.utc) == as_of_utc + timedelta(seconds=1)

        await _insert_ohlcv(
            db,
            [
                OHLCVBarORM(
                    symbol="AAPL.US",
                    bar_timestamp=future_in_minus_8,
                    open=200.0,
                    high=210.0,
                    low=199.0,
                    close=209.0,
                    adjusted_close=209.0,
                    volume=5000,
                    source="test",
                )
            ],
        )

        exporter = QuantExporter(db)
        bars = await exporter.export_ohlcv("AAPL.US", as_of_ts=as_of_utc)
        assert bars == [], (
            f"SQLite timezone look-ahead leak! Future bar {future_in_minus_8.isoformat()} "
            f"(= 12:00:01Z) leaked past as_of_ts=12:00:00Z as {bars}"
        )
    finally:
        await db.close()
