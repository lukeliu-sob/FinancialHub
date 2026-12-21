"""Unified multi-source IntelligencePipeline with failure isolation & dedup (REQ-FH-006)."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Sequence

_SENSITIVE_QUERY_RE = re.compile(r"([?&](?:api_token|api_key|token|key|secret)=)[^&\s'\"]+", re.IGNORECASE)


def _sanitize_error(exc: Exception) -> str:
    msg = f"{type(exc).__name__}: {exc}"
    return _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", msg)

from sqlalchemy import select

from backend.core.config import Settings
from backend.core.models import CredibilityTier, IntelligenceItem
from backend.providers.base import BaseIntelligenceCollector
from backend.storage.database import DatabaseManager, IntelligenceItemORM


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class CollectorRunReport:
    source_id: str
    status: str  # "ok" | "skipped_circuit_open" | "failed"
    fetched_count: int = 0
    persisted_count: int = 0
    error: str | None = None


@dataclass
class PipelineRunSummary:
    items_persisted: int = 0
    duplicates_skipped: int = 0
    reports: list[CollectorRunReport] = field(default_factory=list)


class IntelligencePipeline:
    """Runs heterogeneous collectors in isolation, deduplicates by content_hash, and persists."""

    def __init__(
        self,
        db: DatabaseManager,
        collectors: Sequence[BaseIntelligenceCollector],
    ) -> None:
        self.db = db
        self.collectors = list(collectors)

    async def _run_collector(
        self, collector: BaseIntelligenceCollector, query: str | None, limit_per_source: int
    ) -> tuple[CollectorRunReport, list[IntelligenceItem]]:
        """Fetch one source; any failure is contained in its own report (REQ-FH-006)."""
        if collector.circuit_breaker.is_open:
            return (
                CollectorRunReport(
                    source_id=collector.source_id,
                    status="skipped_circuit_open",
                    error="Circuit breaker is open",
                ),
                [],
            )
        try:
            await collector.rate_limiter.acquire()
            items = await collector.collect(query=query, limit=limit_per_source)
            collector.circuit_breaker.record_success()
            return CollectorRunReport(source_id=collector.source_id, status="ok", fetched_count=len(items)), items
        except Exception as exc:
            collector.circuit_breaker.record_failure()
            return (
                CollectorRunReport(source_id=collector.source_id, status="failed", error=_sanitize_error(exc)),
                [],
            )

    async def run_once(self, query: str | None = None, limit_per_source: int = 20) -> PipelineRunSummary:
        """Fetch every source concurrently, then persist once in collector order (deterministic dedup)."""
        summary = PipelineRunSummary()
        results = await asyncio.gather(
            *(self._run_collector(c, query, limit_per_source) for c in self.collectors)
        )
        collected_batch: list[IntelligenceItem] = []
        for report, items in results:
            summary.reports.append(report)
            collected_batch.extend(items)

        persisted, dupes, per_source_persisted = await self._persist_items_with_counts(collected_batch)
        for report in summary.reports:
            if report.status == "ok":
                report.persisted_count = per_source_persisted.get(report.source_id, 0)
        summary.items_persisted = persisted
        summary.duplicates_skipped = dupes
        return summary

    async def persist_items(self, items: Sequence[IntelligenceItem]) -> tuple[int, int]:
        """Persist IntelligenceItem rows idempotently, skipping duplicate content_hash entries."""
        persisted, dupes, _ = await self._persist_items_with_counts(items)
        return persisted, dupes

    async def _persist_items_with_counts(
        self, items: Sequence[IntelligenceItem]
    ) -> tuple[int, int, dict[str, int]]:
        if not items:
            return 0, 0, {}

        unique_in_batch: dict[str, IntelligenceItem] = {}
        dupes = 0
        for item in items:
            if item.content_hash in unique_in_batch:
                dupes += 1
            else:
                unique_in_batch[item.content_hash] = item

        persisted = 0
        per_source: dict[str, int] = {}
        async with self.db.session_factory() as session:
            hashes = list(unique_in_batch.keys())
            existing_stmt = select(IntelligenceItemORM.content_hash).where(
                IntelligenceItemORM.content_hash.in_(hashes)
            )
            existing_hashes = set((await session.execute(existing_stmt)).scalars().all())

            for chash, item in unique_in_batch.items():
                if chash in existing_hashes:
                    dupes += 1
                    continue
                session.add(
                    IntelligenceItemORM(
                        source_id=item.source_id,
                        source_type=item.source_type,
                        credibility_tier=item.credibility_tier.value,
                        title=item.title,
                        url=item.url,
                        raw_text=item.raw_text,
                        published_at=_as_utc(item.published_at),
                        ingested_at=_as_utc(item.ingested_at),
                        content_hash=item.content_hash,
                        related_symbols_json=json.dumps(item.related_symbols, ensure_ascii=False),
                        category=item.category,
                        sentiment_score=item.sentiment_score,
                    )
                )
                persisted += 1
                per_source[item.source_id] = per_source.get(item.source_id, 0) + 1
            await session.commit()

        return persisted, dupes, per_source

    async def query_items(
        self,
        *,
        tiers: Sequence[CredibilityTier] | None = None,
        limit: int = 50,
    ) -> list[IntelligenceItem]:
        if tiers is not None and len(tiers) == 0:
            return []
        async with self.db.session_factory() as session:
            stmt = select(IntelligenceItemORM).order_by(IntelligenceItemORM.published_at.desc()).limit(limit)
            if tiers is not None:
                stmt = stmt.where(IntelligenceItemORM.credibility_tier.in_([t.value for t in tiers]))
            rows = (await session.execute(stmt)).scalars().all()
            return [
                IntelligenceItem(
                    source_id=r.source_id,
                    source_type=r.source_type,
                    credibility_tier=CredibilityTier(r.credibility_tier),
                    title=r.title,
                    url=r.url,
                    raw_text=r.raw_text,
                    published_at=_as_utc(r.published_at),
                    ingested_at=_as_utc(r.ingested_at),
                    content_hash=r.content_hash,
                    related_symbols=json.loads(r.related_symbols_json or "[]"),
                    category=r.category,
                    sentiment_score=r.sentiment_score,
                )
                for r in rows
            ]


WAVE2_RSS_FEEDS: tuple[tuple[str, str, CredibilityTier, str], ...] = (
    ("ecb_press_rss", "https://www.ecb.europa.eu/rss/press.xml", CredibilityTier.T1_OFFICIAL, "macro"),
    ("bis_press_rss", "https://www.bis.org/doclist/all_pressrels.rss", CredibilityTier.T1_OFFICIAL, "macro"),
    (
        "marketwatch_top_rss",
        "https://feeds.content.dowjones.io/public/rss/mw_topstories",
        CredibilityTier.T2_MEDIA,
        "general",
    ),
    ("wsj_markets_rss", "https://feeds.a.dj.com/rss/RSSMarketsMain.xml", CredibilityTier.T2_MEDIA, "general"),
    ("ft_markets_rss", "https://www.ft.com/markets?format=rss", CredibilityTier.T2_MEDIA, "general"),
    ("investinglive_rss", "https://investinglive.com/feed/", CredibilityTier.T2_MEDIA, "general"),
    ("scmp_business_rss", "https://www.scmp.com/rss/92/feed", CredibilityTier.T2_MEDIA, "general"),
)


def build_default_pipeline(db: DatabaseManager, settings: Settings) -> IntelligencePipeline:
    """Construct the standard Wave 1 + Wave 2 IntelligencePipeline shared by API and worker."""
    from backend.providers.news.collectors import (
        EODHDNewsCollector,
        HackerNewsCollector,
        RSSIntelligenceCollector,
        Sina7x24Collector,
        ZhihuOpenPlatformCollector,
    )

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
    # REQ-FH-039: Wave 2 RSS sources, probed live on 2026-12-18.
    for source_id, feed_url, tier, category in WAVE2_RSS_FEEDS:
        collectors.append(
            RSSIntelligenceCollector(
                source_id=source_id,
                feed_url=feed_url,
                credibility_tier=tier,
                category=category,
            )
        )
    if settings.eodhd_api_key:
        collectors.append(EODHDNewsCollector(api_key=settings.eodhd_api_key))
    if settings.zhihu_access_secret:
        collectors.append(ZhihuOpenPlatformCollector(access_secret=settings.zhihu_access_secret))

    return IntelligencePipeline(db, collectors)
