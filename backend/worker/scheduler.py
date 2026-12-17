"""Resident async scheduler for periodic market refresh and intelligence ingestion (M3.4).

Runs as a separate process (`python -m backend.worker.scheduler`) in cloud Docker Compose
deployments so scheduled ingestion never blocks the FastAPI request loop.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import signal
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Sequence

from backend.core.config import Settings
from backend.core.models import CanonicalSymbol, CredibilityTier
from backend.providers.base import BaseIntelligenceCollector
from backend.providers.market.registry import EODHDMarketProvider
from backend.providers.news.collectors import (
    EODHDNewsCollector,
    HackerNewsCollector,
    RSSIntelligenceCollector,
    Sina7x24Collector,
    ZhihuOpenPlatformCollector,
)
from backend.providers.news.pipeline import IntelligencePipeline, PipelineRunSummary
from backend.storage.database import DatabaseManager
from backend.storage.market_store import ReadThroughStore

logger = logging.getLogger(__name__)

DEFAULT_WATCHLIST: tuple[str, ...] = ("AAPL.US", "0700.HK", "600519.SHG")
_SENSITIVE_QUERY_RE = re.compile(r"([?&](?:api_token|api_key|token|key|secret)=)[^&\s'\"]+", re.IGNORECASE)


def sanitize_exception(exc: Exception) -> str:
    """Redact URL query secrets (e.g., api_token) before logging or storing errors (REQ-FH-012)."""
    return _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", f"{type(exc).__name__}: {exc}")


@dataclass
class WorkerRunReport:
    started_at: datetime
    finished_at: datetime
    symbols_refreshed: dict[str, int] = field(default_factory=dict)
    symbol_errors: dict[str, str] = field(default_factory=dict)
    intelligence_summary: PipelineRunSummary | None = None
    intelligence_error: str | None = None


class WorkerScheduler:
    """Periodic async worker with isolated error handling and graceful shutdown."""

    def __init__(
        self,
        *,
        market_store: ReadThroughStore,
        pipeline: IntelligencePipeline,
        watchlist: Sequence[str] = DEFAULT_WATCHLIST,
        lookback_days: int = 7,
        interval_seconds: float = 900.0,
        force_refresh: bool = False,
    ) -> None:
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("interval_seconds must be a finite positive number.")
        if lookback_days <= 0:
            raise ValueError("lookback_days must be positive.")
        self.market_store = market_store
        self.pipeline = pipeline
        valid_symbols: list[str] = []
        for raw_sym in watchlist:
            try:
                valid_symbols.append(str(CanonicalSymbol.normalize(raw_sym)))
            except ValueError:
                logger.warning("Skipping invalid watchlist symbol: %r", raw_sym)
        self.watchlist = valid_symbols
        self.lookback_days = lookback_days
        self.interval_seconds = interval_seconds
        self.force_refresh = force_refresh
        self._stop_event = asyncio.Event()

    def request_stop(self) -> None:
        self._stop_event.set()

    async def run_once(self) -> WorkerRunReport:
        """Execute one full ingestion cycle with per-symbol and pipeline failure isolation."""
        started = datetime.now(timezone.utc)
        end_date = started.date()
        start_date = end_date - timedelta(days=self.lookback_days)

        symbols_refreshed: dict[str, int] = {}
        symbol_errors: dict[str, str] = {}

        for symbol in self.watchlist:
            if self._stop_event.is_set():
                break
            try:
                bars = await self.market_store.get_ohlcv(
                    symbol,
                    start_date,
                    end_date,
                    force_refresh=self.force_refresh,
                )
                symbols_refreshed[symbol] = len(bars)
            except Exception as exc:
                safe_err = sanitize_exception(exc)
                logger.warning("Market refresh failed for %s: %s", symbol, safe_err)
                symbol_errors[symbol] = safe_err

        intel_summary: PipelineRunSummary | None = None
        intel_error: str | None = None
        if not self._stop_event.is_set():
            try:
                intel_summary = await self.pipeline.run_once()
            except Exception as exc:
                safe_err = sanitize_exception(exc)
                logger.warning("Intelligence pipeline run failed: %s", safe_err)
                intel_error = safe_err

        return WorkerRunReport(
            started_at=started,
            finished_at=datetime.now(timezone.utc),
            symbols_refreshed=symbols_refreshed,
            symbol_errors=symbol_errors,
            intelligence_summary=intel_summary,
            intelligence_error=intel_error,
        )

    async def run_forever(self, *, max_cycles: int | None = None) -> list[WorkerRunReport]:
        """Run cycles until request_stop() is called or max_cycles is reached."""
        reports: list[WorkerRunReport] = []
        cycles = 0
        while not self._stop_event.is_set():
            report = await self.run_once()
            if max_cycles is not None:
                reports.append(report)
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                continue
        return reports


def build_default_scheduler(settings: Settings) -> tuple[DatabaseManager, WorkerScheduler]:
    """Construct a resident WorkerScheduler wired from environment Settings."""
    db = DatabaseManager(settings.database_url)
    store = ReadThroughStore(db, EODHDMarketProvider(api_key=settings.eodhd_api_key))

    collectors: list[BaseIntelligenceCollector] = [
        RSSIntelligenceCollector(
            source_id="fed_press_rss",
            feed_url="https://www.federalreserve.gov/feeds/press_all.xml",
            credibility_tier=CredibilityTier.T1_OFFICIAL,
            category="macro",
        ),
        RSSIntelligenceCollector(
            source_id="cnbc_markets_rss",
            feed_url="https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",
            credibility_tier=CredibilityTier.T2_MEDIA,
            category="general",
        ),
        Sina7x24Collector(),
        HackerNewsCollector(),
    ]
    if settings.eodhd_api_key:
        collectors.append(EODHDNewsCollector(api_key=settings.eodhd_api_key))
    if settings.zhihu_access_secret:
        collectors.append(ZhihuOpenPlatformCollector(access_secret=settings.zhihu_access_secret))

    pipeline = IntelligencePipeline(db, collectors)
    raw_watchlist = os.getenv("WORKER_WATCHLIST", ",".join(DEFAULT_WATCHLIST))
    watchlist = [s.strip() for s in raw_watchlist.split(",") if s.strip()]
    interval = float(os.getenv("WORKER_INTERVAL_SECONDS", "900"))
    scheduler = WorkerScheduler(
        market_store=store,
        pipeline=pipeline,
        watchlist=watchlist,
        interval_seconds=interval,
    )
    return db, scheduler


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    db, scheduler = build_default_scheduler(settings)
    await db.init_db()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, scheduler.request_stop)
        except NotImplementedError:
            pass

    try:
        logger.info("Starting FinancialHub resident worker (interval=%ss)", scheduler.interval_seconds)
        await scheduler.run_forever()
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(_main())
