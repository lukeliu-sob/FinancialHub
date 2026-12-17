"""Unit tests for resident WorkerScheduler isolation and graceful stop (M3.4)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from backend.core.models import CredibilityTier, IntelligenceItem, OHLCVBar
from backend.providers.base import BaseIntelligenceCollector, BaseMarketProvider, ProviderUnavailableError
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager
from backend.storage.market_store import ReadThroughStore
from backend.worker.scheduler import WorkerScheduler


class _PartialFailMarketProvider(BaseMarketProvider):
    provider_id = "partial_fail"

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        if symbol == "0700.HK":
            raise ProviderUnavailableError("HK upstream timeout")
        return [
            OHLCVBar(
                symbol=symbol,
                bar_timestamp=datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc),
                open=100.0,
                high=105.0,
                low=99.0,
                close=104.0,
                adjusted_close=104.0,
                volume=50000,
                source="partial_fail",
            )
        ]

    async def fetch_latest_quote(self, symbol):
        raise NotImplementedError

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        return []


class _StaticCollector(BaseIntelligenceCollector):
    source_id = "worker_test_rss"
    source_type = "rss"
    credibility_tier = CredibilityTier.T2_MEDIA

    async def collect(self, query=None, limit=20):
        return [
            IntelligenceItem(
                source_id=self.source_id,
                source_type=self.source_type,
                credibility_tier=self.credibility_tier,
                title="Worker ingested item",
                raw_text="Scheduled update.",
                published_at=datetime(2026, 12, 16, 8, 0, tzinfo=timezone.utc),
                related_symbols=["AAPL.US"],
            )
        ]


@pytest.mark.asyncio
async def test_worker_scheduler_isolates_symbol_failure_and_stops_cleanly(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'worker.db'}")
    await db.init_db()
    try:
        store = ReadThroughStore(db, _PartialFailMarketProvider())
        pipeline = IntelligencePipeline(db, [_StaticCollector()])
        scheduler = WorkerScheduler(
            market_store=store,
            pipeline=pipeline,
            watchlist=["AAPL.US", "0700.HK"],
            lookback_days=7,
            interval_seconds=0.05,
        )

        reports = await scheduler.run_forever(max_cycles=2)
        assert len(reports) == 2

        first = reports[0]
        assert first.symbols_refreshed["AAPL.US"] == 1
        assert "0700.HK" in first.symbol_errors
        assert first.intelligence_summary is not None
        assert first.intelligence_summary.items_persisted == 1

        # Second cycle deduplicates the same intelligence item
        second = reports[1]
        assert second.intelligence_summary is not None
        assert second.intelligence_summary.items_persisted == 0
        assert second.intelligence_summary.duplicates_skipped == 1
    finally:
        await db.close()


class _RecordingMarketProvider(_PartialFailMarketProvider):
    provider_id = "recording"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.on_fetch = None

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        self.calls.append(symbol)
        if self.on_fetch is not None:
            self.on_fetch(symbol)
        return await super().fetch_ohlcv(symbol, start_date, end_date)


class _CountingCollector(_StaticCollector):
    def __init__(self) -> None:
        self.collect_calls = 0

    async def collect(self, query=None, limit=20):
        self.collect_calls += 1
        return await super().collect(query=query, limit=limit)


def _scheduler(db, provider, collectors, **kwargs) -> WorkerScheduler:
    return WorkerScheduler(
        market_store=ReadThroughStore(db, provider),
        pipeline=IntelligencePipeline(db, collectors),
        **kwargs,
    )


@pytest.mark.asyncio
async def test_worker_skips_invalid_watchlist_symbols_without_raising(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'w.db'}")
    await db.init_db()
    try:
        provider = _RecordingMarketProvider()
        scheduler = _scheduler(
            db,
            provider,
            [],
            watchlist=["AAPL", "", "   ", "../etc/passwd", "DROP TABLE;", " aapl.us ", "600519.SHG"],
            interval_seconds=0.01,
        )
        assert scheduler.watchlist == ["AAPL.US", "600519.SHG"]

        report = await scheduler.run_once()
        assert provider.calls == ["AAPL.US", "600519.SHG"]
        assert set(report.symbols_refreshed) == {"AAPL.US", "600519.SHG"}
        assert report.symbol_errors == {}
    finally:
        await db.close()


@pytest.mark.parametrize("bad_interval", [float("nan"), float("inf"), float("-inf"), 0, 0.0, -1.0])
def test_worker_rejects_non_finite_or_non_positive_interval(tmp_path, bad_interval: float) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'w.db'}")
    with pytest.raises(ValueError, match="interval_seconds"):
        _scheduler(db, _RecordingMarketProvider(), [], interval_seconds=bad_interval)


@pytest.mark.asyncio
async def test_worker_request_stop_mid_cycle_halts_remaining_symbols_and_pipeline(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'w.db'}")
    await db.init_db()
    try:
        provider = _RecordingMarketProvider()
        collector = _CountingCollector()
        scheduler = _scheduler(
            db,
            provider,
            [collector],
            watchlist=["AAPL.US", "600519.SHG", "0700.HK"],
            interval_seconds=60.0,  # would hang the test if the stop signal were ignored
        )
        provider.on_fetch = lambda _sym: scheduler.request_stop()

        reports = await asyncio.wait_for(scheduler.run_forever(max_cycles=5), timeout=5.0)

        assert len(reports) == 1
        assert provider.calls == ["AAPL.US"]
        assert reports[0].symbols_refreshed == {"AAPL.US": 1}
        assert collector.collect_calls == 0
        assert reports[0].intelligence_summary is None
        assert reports[0].intelligence_error is None
    finally:
        await db.close()


def test_worker_sanitize_exception_redacts_api_token_in_urls() -> None:
    from backend.worker.scheduler import sanitize_exception

    exc = RuntimeError("GET https://eodhd.com/api/eod/AAPL.US?api_token=demo_value_123&fmt=json failed 401")
    redacted = sanitize_exception(exc)
    assert "demo_value_123" not in redacted
    assert "api_token=[REDACTED]" in redacted


class _QueryAwareCollector(BaseIntelligenceCollector):
    source_id = "query_aware_news"
    source_type = "news_api"
    credibility_tier = CredibilityTier.T2_MEDIA

    def __init__(self) -> None:
        super().__init__()
        self.queries: list[str | None] = []

    async def collect(self, query=None, limit=20):
        self.queries.append(query)
        if query is None:
            return []
        return [
            IntelligenceItem(
                source_id=self.source_id,
                source_type=self.source_type,
                credibility_tier=self.credibility_tier,
                title=f"News for {query}",
                raw_text=f"Body for {query}",
                published_at=datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc),
                related_symbols=[query],
            )
        ]


@pytest.mark.asyncio
async def test_worker_scheduler_ingests_per_symbol_watchlist_intelligence(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'worker_sym_intel.db'}")
    await db.init_db()
    try:
        collector = _QueryAwareCollector()
        scheduler = _scheduler(
            db,
            _RecordingMarketProvider(),
            [collector],
            watchlist=["AAPL.US", "600519.SHG"],
            interval_seconds=0.05,
        )
        report = await scheduler.run_once()
        assert collector.queries == [None, "AAPL.US", "600519.SHG"]
        assert report.symbol_intelligence_summaries["AAPL.US"].items_persisted == 1
        assert report.symbol_intelligence_summaries["600519.SHG"].items_persisted == 1
        assert report.symbol_intelligence_errors == {}
    finally:
        await db.close()
