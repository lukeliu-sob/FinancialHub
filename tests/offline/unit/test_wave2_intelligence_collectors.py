"""Offline tests for the Wave 2 RSS sources (REQ-FH-039)."""

from __future__ import annotations

from datetime import timezone

import httpx
import pytest

from backend.core.config import Settings
from backend.core.models import CredibilityTier
from backend.providers.news.collectors import RSS_USER_AGENT, RSSIntelligenceCollector
from backend.providers.news.pipeline import WAVE2_RSS_FEEDS, IntelligencePipeline, build_default_pipeline
from backend.storage.database import DatabaseManager

EXPECTED_TIERS = {
    "ecb_press_rss": CredibilityTier.T1_OFFICIAL,
    "bis_press_rss": CredibilityTier.T1_OFFICIAL,
    "marketwatch_top_rss": CredibilityTier.T2_MEDIA,
    "wsj_markets_rss": CredibilityTier.T2_MEDIA,
    "ft_markets_rss": CredibilityTier.T2_MEDIA,
    "investinglive_rss": CredibilityTier.T2_MEDIA,
    "scmp_business_rss": CredibilityTier.T2_MEDIA,
}


def _feed(source_id: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>{source_id}</title>
  <item>
    <title>{source_id} headline one</title>
    <link>https://example.org/{source_id}/1</link>
    <description>Short summary for {source_id}.</description>
    <pubDate>Fri, 18 Dec 2026 08:30:00 +0100</pubDate>
  </item>
  <item>
    <title>{source_id} headline two</title>
    <link>https://example.org/{source_id}/2</link>
    <description>Second summary.</description>
    <pubDate>Thu, 17 Dec 2026 22:00:00 GMT</pubDate>
  </item>
</channel></rss>
"""


def test_default_pipeline_registers_the_seven_wave2_sources(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'wave2_registry.db'}")
    pipeline = build_default_pipeline(db, Settings(database_url=db.database_url))
    by_id = {c.source_id: c for c in pipeline.collectors}
    for source_id, tier in EXPECTED_TIERS.items():
        assert source_id in by_id, source_id
        collector = by_id[source_id]
        assert isinstance(collector, RSSIntelligenceCollector)
        assert collector.credibility_tier is tier
        assert collector.feed_url.startswith("https://")
    assert len({c.source_id for c in pipeline.collectors}) == len(pipeline.collectors)
    assert {f[0] for f in WAVE2_RSS_FEEDS} == set(EXPECTED_TIERS)
    # Wave 1 sources stay in place.
    assert {"fed_press_rss", "cnbc_markets_rss", "sina_7x24", "hacker_news"} <= set(by_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("source_id", sorted(EXPECTED_TIERS))
async def test_wave2_feed_normalizes_with_utc_timestamps(source_id: str) -> None:
    seen_agents: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_agents.append(request.headers.get("user-agent", ""))
        return httpx.Response(200, text=_feed(source_id))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = RSSIntelligenceCollector(
            source_id=source_id,
            feed_url=f"https://feeds.example/{source_id}.xml",
            credibility_tier=EXPECTED_TIERS[source_id],
            client=client,
        )
        items = await collector.collect(limit=10)

    assert seen_agents == [RSS_USER_AGENT]
    assert [i.title for i in items] == [f"{source_id} headline one", f"{source_id} headline two"]
    assert all(i.source_id == source_id and i.credibility_tier is EXPECTED_TIERS[source_id] for i in items)
    assert all(i.published_at.tzinfo is timezone.utc for i in items)
    assert items[0].published_at.hour == 7  # 08:30 +01:00 normalized to UTC


@pytest.mark.asyncio
async def test_failing_wave2_feed_does_not_affect_the_others(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "ft_markets_rss" in request.url.path:
            return httpx.Response(503, text="unavailable")
        sid = request.url.path.strip("/").removesuffix(".xml")
        return httpx.Response(200, text=_feed(sid))

    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'wave2_isolation.db'}")
    await db.init_db()
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            collectors = [
                RSSIntelligenceCollector(
                    source_id=sid,
                    feed_url=f"https://feeds.example/{sid}.xml",
                    credibility_tier=tier,
                    client=client,
                )
                for sid, tier in EXPECTED_TIERS.items()
            ]
            summary = await IntelligencePipeline(db, collectors).run_once()
    finally:
        await db.close()

    statuses = {r.source_id: r.status for r in summary.reports}
    assert statuses.pop("ft_markets_rss") == "failed"
    assert set(statuses.values()) == {"ok"}
    assert summary.items_persisted == 2 * 6
