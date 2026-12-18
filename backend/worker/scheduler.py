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
from backend.core.models import CanonicalSymbol
from backend.providers.catalog.sources import BaseCatalogSource, default_catalog_sources
from backend.providers.market.registry import build_default_market_provider
from backend.providers.news.article_text import ArticleTextFetcher, ArticleTextRunReport
from backend.providers.news.pipeline import (
    IntelligencePipeline,
    PipelineRunSummary,
    build_default_pipeline,
)
from backend.storage.database import DatabaseManager
from backend.storage.instrument_catalog import InstrumentCatalog
from backend.storage.market_store import ReadThroughStore
from backend.storage.watchlist_store import WatchlistStore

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
    symbol_intelligence_summaries: dict[str, PipelineRunSummary] = field(default_factory=dict)
    symbol_intelligence_errors: dict[str, str] = field(default_factory=dict)
    cycle_symbols: list[str] = field(default_factory=list)
    watchlist_error: str | None = None
    catalog_synced: dict[str, int] = field(default_factory=dict)
    catalog_errors: dict[str, str] = field(default_factory=dict)
    article_text_summary: ArticleTextRunReport | None = None
    article_text_error: str | None = None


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
        watchlist_store: WatchlistStore | None = None,
        instrument_catalog: InstrumentCatalog | None = None,
        catalog_sources: Sequence[BaseCatalogSource] = (),
        catalog_max_age: timedelta = timedelta(hours=24),
        article_text_fetcher: ArticleTextFetcher | None = None,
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
        self.watchlist_store = watchlist_store
        self.instrument_catalog = instrument_catalog
        self.catalog_sources = list(catalog_sources)
        self.catalog_max_age = catalog_max_age
        self.article_text_fetcher = article_text_fetcher
        self._stop_event = asyncio.Event()

    def request_stop(self) -> None:
        self._stop_event.set()

    async def _cycle_symbols(self) -> tuple[list[str], str | None]:
        """REQ-FH-022: union of WORKER_WATCHLIST and the persisted Watchlist, static symbols first."""
        symbols = list(self.watchlist)
        if self.watchlist_store is None:
            return symbols, None
        try:
            persisted = await self.watchlist_store.symbols()
        except Exception as exc:
            safe_err = sanitize_exception(exc)
            logger.warning("Loading persisted watchlist failed: %s", safe_err)
            return symbols, safe_err
        for sym in persisted:
            if sym not in symbols:
                symbols.append(sym)
        return symbols, None

    async def _sync_catalog_if_stale(self, report_synced: dict[str, int], report_errors: dict[str, str]) -> None:
        if self.instrument_catalog is None:
            return
        for source in self.catalog_sources:
            if self._stop_event.is_set():
                return
            try:
                if await self.instrument_catalog.is_stale(source.listing_exchange, self.catalog_max_age):
                    result = await self.instrument_catalog.sync(source)
                    report_synced[source.listing_exchange] = result.total
            except Exception as exc:
                safe_err = sanitize_exception(exc)
                logger.warning("Catalog sync failed for %s: %s", source.listing_exchange, safe_err)
                report_errors[source.listing_exchange] = safe_err

    async def run_once(self) -> WorkerRunReport:
        """Execute one full ingestion cycle with per-symbol and pipeline failure isolation."""
        started = datetime.now(timezone.utc)
        end_date = started.date()
        start_date = end_date - timedelta(days=self.lookback_days)

        symbols_refreshed: dict[str, int] = {}
        symbol_errors: dict[str, str] = {}
        catalog_synced: dict[str, int] = {}
        catalog_errors: dict[str, str] = {}
        await self._sync_catalog_if_stale(catalog_synced, catalog_errors)
        cycle_symbols, watchlist_error = await self._cycle_symbols()

        for symbol in cycle_symbols:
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
        symbol_intel_summaries: dict[str, PipelineRunSummary] = {}
        symbol_intel_errors: dict[str, str] = {}
        if not self._stop_event.is_set():
            try:
                intel_summary = await self.pipeline.run_once()
            except Exception as exc:
                safe_err = sanitize_exception(exc)
                logger.warning("Intelligence pipeline run failed: %s", safe_err)
                intel_error = safe_err

        for symbol in cycle_symbols:
            if self._stop_event.is_set():
                break
            try:
                symbol_intel_summaries[symbol] = await self.pipeline.run_once(
                    query=symbol,
                    limit_per_source=10,
                )
            except Exception as exc:
                safe_err = sanitize_exception(exc)
                logger.warning("Symbol intelligence run failed for %s: %s", symbol, safe_err)
                symbol_intel_errors[symbol] = safe_err

        # REQ-FH-040: article page text is fetched only here, after ingestion, never by an API route.
        article_summary: ArticleTextRunReport | None = None
        article_error: str | None = None
        if self.article_text_fetcher is not None and not self._stop_event.is_set():
            try:
                article_summary = await self.article_text_fetcher.run_pending()
            except Exception as exc:
                article_error = sanitize_exception(exc)
                logger.warning("Article text fetch failed: %s", article_error)

        return WorkerRunReport(
            started_at=started,
            finished_at=datetime.now(timezone.utc),
            symbols_refreshed=symbols_refreshed,
            symbol_errors=symbol_errors,
            intelligence_summary=intel_summary,
            intelligence_error=intel_error,
            symbol_intelligence_summaries=symbol_intel_summaries,
            symbol_intelligence_errors=symbol_intel_errors,
            cycle_symbols=cycle_symbols,
            watchlist_error=watchlist_error,
            catalog_synced=catalog_synced,
            catalog_errors=catalog_errors,
            article_text_summary=article_summary,
            article_text_error=article_error,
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
    store = ReadThroughStore(db, build_default_market_provider(settings.eodhd_api_key))
    pipeline = build_default_pipeline(db, settings)
    raw_watchlist = os.getenv("WORKER_WATCHLIST", ",".join(DEFAULT_WATCHLIST))
    watchlist = [s.strip() for s in raw_watchlist.split(",") if s.strip()]
    interval = float(os.getenv("WORKER_INTERVAL_SECONDS", "900"))
    scheduler = WorkerScheduler(
        market_store=store,
        pipeline=pipeline,
        watchlist=watchlist,
        interval_seconds=interval,
        watchlist_store=WatchlistStore(db),
        instrument_catalog=InstrumentCatalog(db),
        catalog_sources=default_catalog_sources(settings.eodhd_api_key),
        article_text_fetcher=ArticleTextFetcher(db, settings.article_text_sources),
    )
    return db, scheduler


async def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # REQ-FH-012: httpx logs full request URLs at INFO, which include api_token query parameters.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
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
