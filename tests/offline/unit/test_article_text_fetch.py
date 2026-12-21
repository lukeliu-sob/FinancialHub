"""Offline tests for the worker-only article text fetch (REQ-FH-040)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from backend.core.config import DEFAULT_ARTICLE_TEXT_SOURCES, Settings
from backend.core.models import CredibilityTier, IntelligenceItem
from backend.providers.news import article_text as at
from backend.providers.news.article_text import ArticleTextFetcher, ArticleTextStatus
from backend.providers.news.pipeline import IntelligencePipeline, build_default_pipeline
from backend.quant.exporter import QuantExporter
from backend.storage.database import DatabaseManager, IntelligenceArticleTextORM, IntelligenceItemORM

ROOT = Path(__file__).resolve().parents[3]

ARTICLE_HTML = """<html><head><title>Fed holds rates</title></head><body>
<nav>Home | Markets | Sign in</nav>
<article>
<h1>Federal Reserve holds rates steady</h1>
<p>The Federal Open Market Committee decided on Wednesday to keep the target range for the federal
funds rate unchanged, citing a labor market that remains solid and inflation that has eased.</p>
<p>Officials said they will continue to assess incoming data, the evolving outlook and the balance of
risks before making further adjustments, and noted that balance sheet runoff will proceed as planned.</p>
<p>Markets reacted calmly, with Treasury yields little changed and equities trading near record highs
in afternoon trading after the statement was released to the public.</p>
</article>
<footer>Copyright 2026</footer>
</body></html>"""

PAYWALL_HTML = "<html><body><div class='paywall'>Subscribe to continue</div></body></html>"


class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _item(source_id: str, url: str, raw_text: str = "Short summary.", tier=CredibilityTier.T2_MEDIA):
    return IntelligenceItem(
        source_id=source_id,
        source_type="rss",
        credibility_tier=tier,
        title=f"Headline {url}",
        url=url,
        raw_text=raw_text,
        published_at=datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc),
    )


async def _db(tmp_path, name: str) -> DatabaseManager:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / name}")
    await db.init_db()
    return db


def _site(requests: list[str], pages: dict[str, httpx.Response], robots: dict[str, str] | None = None):
    robots = robots or {}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path == "/robots.txt":
            body = robots.get(request.url.host)
            return httpx.Response(200, text=body) if body is not None else httpx.Response(404)
        return pages.get(str(request.url), httpx.Response(404))

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_fetch_statuses_and_unchanged_ingested_rows(tmp_path) -> None:
    db = await _db(tmp_path, "article_status.db")
    try:
        items = [
            _item("cnbc_markets_rss", "https://news.example/ok"),
            _item("cnbc_markets_rss", "https://news.example/paywall"),
            _item("cnbc_markets_rss", "https://blocked.example/private/story"),
            _item("cnbc_markets_rss", "https://news.example/huge"),
            _item("cnbc_markets_rss", "https://news.example/timeout"),
            _item("cnbc_markets_rss", "https://down.example/story"),
        ]
        await IntelligencePipeline(db, []).persist_items(items)
        async with db.session_factory() as s:
            before = {r.content_hash: r.raw_text for r in (await s.execute(select(IntelligenceItemORM))).scalars()}

        requests: list[str] = []
        huge = "<html><body>" + ("x" * (at.MAX_RESPONSE_BYTES + 10)) + "</body></html>"
        pages = {
            "https://news.example/ok": httpx.Response(200, text=ARTICLE_HTML),
            "https://news.example/paywall": httpx.Response(200, text=PAYWALL_HTML),
            "https://news.example/huge": httpx.Response(200, text=huge),
            "https://down.example/story": httpx.Response(500, text="err"),
        }
        transport = _site(requests, pages, robots={"blocked.example": "User-agent: *\nDisallow: /private/\n"})

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/timeout":
                raise httpx.ReadTimeout("slow", request=request)
            return transport.handle_request(request)

        fake = FakeTime()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            fetcher = ArticleTextFetcher(
                db, ["cnbc_markets_rss"], client=client, clock=fake.clock, sleep=fake.sleep
            )
            report = await fetcher.run_pending()

        async with db.session_factory() as s:
            rows = {r.content_hash: r for r in (await s.execute(select(IntelligenceArticleTextORM))).scalars()}
            after = {r.content_hash: r.raw_text for r in (await s.execute(select(IntelligenceItemORM))).scalars()}

        by_url = {i.url: rows[i.content_hash] for i in items}
        ok = by_url["https://news.example/ok"]
        assert ok.full_text_status == ArticleTextStatus.OK.value
        assert "keep the target range for the federal" in ok.full_text
        assert "Sign in" not in ok.full_text and "Copyright 2026" not in ok.full_text
        assert ok.full_text_fetched_at.tzinfo is timezone.utc
        assert by_url["https://news.example/paywall"].full_text_status == "empty_or_paywalled"
        assert by_url["https://blocked.example/private/story"].full_text_status == "blocked_by_robots"
        assert by_url["https://news.example/huge"].full_text_status == "failed"
        assert by_url["https://news.example/timeout"].full_text_status == "failed"
        assert by_url["https://down.example/story"].full_text_status == "failed"
        assert all(r.full_text == "" for u, r in by_url.items() if u != "https://news.example/ok")
        assert report.attempted == 6

        # robots.txt disallow: robots fetched, the page itself never requested.
        assert "https://blocked.example/robots.txt" in requests
        assert "https://blocked.example/private/story" not in requests
        # Ingested rows untouched.
        assert after == before

        # A second run finds nothing pending.
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            again = await ArticleTextFetcher(db, ["cnbc_markets_rss"], client=client, sleep=fake.sleep).run_pending()
        assert again.attempted == 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_same_domain_requests_wait_five_seconds_and_text_is_capped(tmp_path) -> None:
    db = await _db(tmp_path, "article_rate.db")
    try:
        long_para = "<p>" + ("Rates and inflation outlook discussed at length. " * 2000) + "</p>"
        pages = {
            f"https://news.example/{n}": httpx.Response(200, text=f"<html><body><article>{long_para}</article></body></html>")
            for n in range(3)
        }
        await IntelligencePipeline(db, []).persist_items([_item("cnbc_markets_rss", u) for u in pages])
        requests: list[str] = []
        fake = FakeTime()
        times: list[float] = []

        base = _site(requests, pages)

        def handler(request: httpx.Request) -> httpx.Response:
            times.append(fake.now)
            return base.handle_request(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            fetcher = ArticleTextFetcher(db, ["cnbc_markets_rss"], client=client, clock=fake.clock, sleep=fake.sleep)
            report = await fetcher.run_pending()

        assert report.status_counts == {"ok": 3}
        assert len(times) == 4  # robots.txt once, then three pages
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert all(g >= at.DOMAIN_INTERVAL_SECONDS for g in gaps), gaps
        async with db.session_factory() as s:
            texts = [r.full_text for r in (await s.execute(select(IntelligenceArticleTextORM))).scalars()]
        assert all(0 < len(t) <= at.MAX_FULL_TEXT_CHARS for t in texts)
        assert max(len(t) for t in texts) == at.MAX_FULL_TEXT_CHARS
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_only_configured_sources_with_short_text_are_fetched(tmp_path) -> None:
    db = await _db(tmp_path, "article_select.db")
    try:
        await IntelligencePipeline(db, []).persist_items(
            [
                _item("cnbc_markets_rss", "https://news.example/short"),
                _item("cnbc_markets_rss", "https://news.example/long", raw_text="y" * 600),
                _item("hacker_news", "https://news.example/social", tier=CredibilityTier.T3_SOCIAL),
            ]
        )
        fetcher = ArticleTextFetcher(db, ["cnbc_markets_rss"])
        pending = await fetcher.pending_items()
        assert [u for _, u in pending] == ["https://news.example/short"]
        assert await ArticleTextFetcher(db, []).pending_items() == []
    finally:
        await db.close()


def test_default_sources_are_every_t1_and_t2_source_and_no_t3(tmp_path) -> None:
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'cfg.db'}", eodhd_api_key="k", zhihu_access_secret="z")
    pipeline = build_default_pipeline(DatabaseManager(settings.database_url), settings)
    non_social = {c.source_id for c in pipeline.collectors if c.credibility_tier is not CredibilityTier.T3_SOCIAL}
    social = {c.source_id for c in pipeline.collectors if c.credibility_tier is CredibilityTier.T3_SOCIAL}
    assert set(DEFAULT_ARTICLE_TEXT_SOURCES) == non_social
    assert social == {"hacker_news", "zhihu_open"}
    assert settings.article_text_sources == DEFAULT_ARTICLE_TEXT_SOURCES


def test_no_api_route_can_trigger_article_fetch() -> None:
    """REQ-FH-018/040: only the worker imports the fetcher."""
    api_dir = ROOT / "backend" / "api"
    for path in api_dir.rglob("*.py"):
        assert "article_text import" not in path.read_text(encoding="utf-8"), path
    scheduler = (ROOT / "backend" / "worker" / "scheduler.py").read_text(encoding="utf-8")
    assert "ArticleTextFetcher(db, settings.article_text_sources)" in scheduler


@pytest.mark.asyncio
async def test_worker_runs_fetch_after_ingestion_and_exports_exclude_full_text(tmp_path) -> None:
    from backend.worker.scheduler import WorkerScheduler

    db = await _db(tmp_path, "article_worker.db")
    try:
        item = _item("cnbc_markets_rss", "https://news.example/ok")

        from backend.providers.base import BaseIntelligenceCollector

        class OneItem(BaseIntelligenceCollector):
            source_id = "cnbc_markets_rss"
            source_type = "rss"
            credibility_tier = CredibilityTier.T2_MEDIA

            async def collect(self, query=None, limit=20):
                return [] if query else [item]

        class NoBars:
            async def get_ohlcv(self, *a, **k):
                return []

        requests: list[str] = []
        transport = _site(requests, {"https://news.example/ok": httpx.Response(200, text=ARTICLE_HTML)})
        fake = FakeTime()
        async with httpx.AsyncClient(transport=transport) as client:
            scheduler = WorkerScheduler(
                market_store=NoBars(),
                pipeline=IntelligencePipeline(db, [OneItem()]),
                watchlist=[],
                article_text_fetcher=ArticleTextFetcher(
                    db, ["cnbc_markets_rss"], client=client, clock=fake.clock, sleep=fake.sleep
                ),
            )
            report = await scheduler.run_once()

        assert report.intelligence_summary is not None and report.intelligence_summary.items_persisted == 1
        assert report.article_text_error is None
        assert report.article_text_summary is not None and report.article_text_summary.status_counts == {"ok": 1}

        exported = await QuantExporter(db).export_intelligence(as_of_ts=datetime(2027, 1, 1, tzinfo=timezone.utc))
        assert len(exported) == 1
        assert exported[0].full_text is None
        assert "full_text" not in exported[0].model_dump(exclude_none=True)
    finally:
        await db.close()
