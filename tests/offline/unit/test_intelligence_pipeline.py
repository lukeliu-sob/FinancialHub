"""Offline unit & adversarial tests for IntelligencePipeline (REQ-FH-006)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from backend.core.models import CredibilityTier, IntelligenceItem
from backend.providers.base import (
    BaseIntelligenceCollector,
    CircuitBreaker,
    ProviderUnavailableError,
    RateLimiter,
)
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager


class _StubCollector(BaseIntelligenceCollector):
    def __init__(
        self,
        source_id: str,
        tier: CredibilityTier,
        items: list[IntelligenceItem] | None = None,
        *,
        fail_with: Exception | None = None,
        failure_threshold: int = 2,
        recovery_seconds: float = 60.0,
    ) -> None:
        super().__init__(
            rate_limiter=RateLimiter(min_interval_seconds=0),
            circuit_breaker=CircuitBreaker(
                failure_threshold=failure_threshold,
                recovery_seconds=recovery_seconds,
            ),
        )
        self.source_id = source_id
        self.source_type = "rss"
        self.credibility_tier = tier
        self._items = items or []
        self.fail_with = fail_with
        self.call_count = 0

    async def collect(self, query: str | None = None, limit: int = 20) -> list[IntelligenceItem]:
        self.call_count += 1
        if self.fail_with is not None:
            raise self.fail_with
        return list(self._items[:limit])


def _item(
    source_id: str,
    tier: CredibilityTier,
    title: str,
    *,
    url: str | None = None,
    raw_text: str = "body",
    offset_minutes: int = 0,
    symbols: list[str] | None = None,
) -> IntelligenceItem:
    return IntelligenceItem(
        source_id=source_id,
        source_type="rss",
        credibility_tier=tier,
        title=title,
        url=url,
        raw_text=raw_text,
        published_at=datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc) + timedelta(minutes=offset_minutes),
        related_symbols=symbols or [],
        category="macro",
    )


async def test_pipeline_isolates_crashing_collector_from_healthy_collectors() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    try:
        crashing = _StubCollector(
            "broken_source",
            CredibilityTier.T2_MEDIA,
            fail_with=RuntimeError("upstream 502"),
        )
        healthy = _StubCollector(
            "fed_rss",
            CredibilityTier.T1_OFFICIAL,
            items=[
                _item(
                    "fed_rss",
                    CredibilityTier.T1_OFFICIAL,
                    "FOMC holds rates steady",
                    url="https://federalreserve.gov/press/1",
                    symbols=["AAPL.US"],
                )
            ],
        )

        pipeline = IntelligencePipeline(db=db, collectors=[crashing, healthy])
        summary = await pipeline.run_once()

        assert summary.items_persisted == 1
        assert summary.duplicates_skipped == 0
        reports = {r.source_id: r for r in summary.reports}
        assert reports["broken_source"].status == "failed"
        assert "502" in (reports["broken_source"].error or "")
        assert reports["fed_rss"].status == "ok"
        assert reports["fed_rss"].fetched_count == 1

        stored = await pipeline.query_items()
        assert len(stored) == 1
        assert stored[0].source_id == "fed_rss"
        assert stored[0].credibility_tier == CredibilityTier.T1_OFFICIAL
        assert stored[0].published_at.tzinfo == timezone.utc
        assert stored[0].ingested_at.tzinfo == timezone.utc
        assert stored[0].related_symbols == ["AAPL.US"]
    finally:
        await db.close()


async def test_pipeline_circuit_breaker_opens_skips_and_recovers_on_half_open() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    try:
        flaky = _StubCollector(
            "flaky_source",
            CredibilityTier.T3_SOCIAL,
            fail_with=ProviderUnavailableError("rate limited"),
            failure_threshold=2,
            recovery_seconds=60.0,
        )
        pipeline = IntelligencePipeline(db=db, collectors=[flaky])

        # Run 1 & 2: fail and open circuit
        r1 = await pipeline.run_once()
        assert r1.reports[0].status == "failed"
        assert not flaky.circuit_breaker.is_open

        r2 = await pipeline.run_once()
        assert r2.reports[0].status == "failed"
        assert flaky.circuit_breaker.is_open
        assert flaky.call_count == 2

        # Run 3: circuit open -> must skip without calling collect()
        r3 = await pipeline.run_once()
        assert r3.reports[0].status == "skipped_circuit_open"
        assert flaky.call_count == 2

        # Simulate recovery window elapsed -> half-open probe succeeds
        assert flaky.circuit_breaker.opened_at is not None
        flaky.circuit_breaker.opened_at -= 65.0
        flaky.fail_with = None
        flaky._items = [
            _item("flaky_source", CredibilityTier.T3_SOCIAL, "Recovered post", url="https://example.com/1")
        ]

        r4 = await pipeline.run_once()
        assert r4.reports[0].status == "ok"
        assert r4.items_persisted == 1
        assert flaky.call_count == 3
        assert flaky.circuit_breaker.failure_count == 0
        assert not flaky.circuit_breaker.is_open
    finally:
        await db.close()


async def test_pipeline_deduplicates_within_batch_and_across_runs() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    try:
        dup_a = _item("cnbc", CredibilityTier.T2_MEDIA, "CPI cools", url="https://cnbc.com/cpi")
        dup_b = _item("cnbc", CredibilityTier.T2_MEDIA, "CPI cools (reprint)", url="https://cnbc.com/cpi")
        no_url_1 = _item("sina_7x24", CredibilityTier.T2_MEDIA, "央行降准", url=None, raw_text="流动性释放")  # lang-exempt: Chinese source payload fixture
        no_url_2 = _item("sina_7x24", CredibilityTier.T2_MEDIA, "  央行降准 ", url=None, raw_text=" 流动性释放 ")  # lang-exempt: Chinese source payload fixture
        other_source_same_url = _item(
            "reuters", CredibilityTier.T2_MEDIA, "CPI cools", url="https://cnbc.com/cpi", offset_minutes=5
        )

        collector = _StubCollector(
            "batch_src",
            CredibilityTier.T2_MEDIA,
            items=[dup_a, dup_b, no_url_1, no_url_2, other_source_same_url],
        )
        pipeline = IntelligencePipeline(db=db, collectors=[collector])

        # First run: 3 unique hashes (dup_a, no_url_1, other_source_same_url), 2 within-batch dupes
        s1 = await pipeline.run_once()
        assert s1.items_persisted == 3
        assert s1.duplicates_skipped == 2

        # Second run with identical batch: 0 persisted, all 5 skipped (2 in-batch + 3 DB)
        s2 = await pipeline.run_once()
        assert s2.items_persisted == 0
        assert s2.duplicates_skipped == 5

        all_items = await pipeline.query_items(limit=50)
        assert len(all_items) == 3
        assert len({it.content_hash for it in all_items}) == 3
        # Ordered newest published_at first
        assert all_items[0].published_at >= all_items[1].published_at >= all_items[2].published_at
    finally:
        await db.close()


async def test_pipeline_query_items_filters_by_credibility_tier() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    try:
        c1 = _StubCollector(
            "fed",
            CredibilityTier.T1_OFFICIAL,
            items=[_item("fed", CredibilityTier.T1_OFFICIAL, "Fed statement", url="https://fed.gov/1")],
        )
        c2 = _StubCollector(
            "hn",
            CredibilityTier.T3_SOCIAL,
            items=[_item("hn", CredibilityTier.T3_SOCIAL, "HN thread", url="https://hn.example/1")],
        )
        pipeline = IntelligencePipeline(db=db, collectors=[c1, c2])
        await pipeline.run_once()

        t1_only = await pipeline.query_items(tiers=[CredibilityTier.T1_OFFICIAL])
        assert len(t1_only) == 1
        assert t1_only[0].credibility_tier == CredibilityTier.T1_OFFICIAL

        t3_only = await pipeline.query_items(tiers=[CredibilityTier.T3_SOCIAL])
        assert len(t3_only) == 1
        assert t3_only[0].credibility_tier == CredibilityTier.T3_SOCIAL
    finally:
        await db.close()


async def test_pipeline_report_populates_per_collector_persisted_count() -> None:
    """Adversarial: CollectorRunReport exposes persisted_count; run_once should populate it."""
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    try:
        healthy = _StubCollector(
            "fed_rss",
            CredibilityTier.T1_OFFICIAL,
            items=[
                _item("fed_rss", CredibilityTier.T1_OFFICIAL, "Item 1", url="https://fed.gov/a"),
                _item("fed_rss", CredibilityTier.T1_OFFICIAL, "Item 2", url="https://fed.gov/b"),
            ],
        )
        pipeline = IntelligencePipeline(db=db, collectors=[healthy])
        summary = await pipeline.run_once()

        assert summary.items_persisted == 2
        assert summary.reports[0].fetched_count == 2
        assert summary.reports[0].persisted_count == 2
    finally:
        await db.close()


class _BarrierCollector(BaseIntelligenceCollector):
    """Finishes only after every collector has started: deadlocks if the pipeline runs them one by one."""

    def __init__(self, source_id: str, started: list[str], expected: int, gate: asyncio.Event, fail: bool = False) -> None:
        super().__init__(rate_limiter=RateLimiter(min_interval_seconds=0), circuit_breaker=CircuitBreaker())
        self.source_id = source_id
        self.source_type = "rss"
        self.credibility_tier = CredibilityTier.T2_MEDIA
        self._started = started
        self._expected = expected
        self._gate = gate
        self._fail = fail

    async def collect(self, query: str | None = None, limit: int = 20) -> list[IntelligenceItem]:
        self._started.append(self.source_id)
        if len(self._started) == self._expected:
            self._gate.set()
        await asyncio.wait_for(self._gate.wait(), timeout=2.0)
        if self._fail:
            raise ProviderUnavailableError("upstream down https://x/api?api_token=topsecret")
        return [
            IntelligenceItem(
                source_id=self.source_id,
                source_type="rss",
                credibility_tier=CredibilityTier.T2_MEDIA,
                title=f"{self.source_id} headline",
                url=f"https://example.com/{self.source_id}",
                published_at=datetime(2026, 12, 17, tzinfo=timezone.utc),
            )
        ]


@pytest.mark.asyncio
async def test_pipeline_fetches_sources_concurrently_and_keeps_isolation_and_order() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    try:
        started: list[str] = []
        gate = asyncio.Event()
        ids = ["src_a", "src_b", "src_fail", "src_c"]
        collectors = [_BarrierCollector(i, started, len(ids), gate, fail=(i == "src_fail")) for i in ids]
        summary = await IntelligencePipeline(db, collectors).run_once()

        assert sorted(started) == sorted(ids)  # all started before any could finish
        assert [r.source_id for r in summary.reports] == ids  # reports keep collector order
        statuses = {r.source_id: r.status for r in summary.reports}
        assert statuses == {"src_a": "ok", "src_b": "ok", "src_fail": "failed", "src_c": "ok"}
        failed = next(r for r in summary.reports if r.status == "failed")
        assert "topsecret" not in (failed.error or "")
        assert summary.items_persisted == 3
    finally:
        await db.close()
