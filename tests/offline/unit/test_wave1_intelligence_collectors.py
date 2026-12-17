"""Offline unit & adversarial tests for Wave 1 Intelligence Collectors (REQ-FH-009)."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from backend.core.models import CredibilityTier
from backend.providers.base import ProviderUnavailableError, RateLimiter
from backend.providers.news.collectors import (
    EODHDNewsCollector,
    HackerNewsCollector,
    RSSIntelligenceCollector,
    Sina7x24Collector,
    ZhihuOpenPlatformCollector,
)
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager


FED_RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Federal Reserve Press Releases</title>
    <item>
      <title>Federal Reserve issues FOMC statement on interest rates</title>
      <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261217a.htm</link>
      <description>The Committee decided to maintain the target range for the federal funds rate.</description>
      <pubDate>Thu, 17 Dec 2026 19:00:00 GMT</pubDate>
    </item>
    <item>
      <title></title>
      <link>https://www.federalreserve.gov/empty</link>
      <description>Empty title must be skipped.</description>
      <pubDate>Thu, 17 Dec 2026 18:00:00 GMT</pubDate>
    </item>
    <item>
      <title>Supervisory guidance on bank liquidity</title>
      <link>https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261216a.htm</link>
      <description>Updated liquidity stress test parameters.</description>
      <pubDate>Wed, 16 Dec 2026 14:30:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""

CNBC_ATOM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>CNBC Markets</title>
  <entry>
    <title>Stocks rally after tame inflation print</title>
    <link href="https://www.cnbc.com/2026/12/17/stocks-rally.html"/>
    <summary>S&amp;P 500 advances 1.2% as Treasury yields ease.</summary>
    <updated>2026-12-17T15:45:00Z</updated>
  </entry>
</feed>
"""


async def test_rss_collector_fed_t1_and_cnbc_t2_normalization() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "federalreserve.gov" in str(request.url):
            return httpx.Response(200, text=FED_RSS_XML)
        if "cnbc.com" in str(request.url):
            return httpx.Response(200, text=CNBC_ATOM_XML)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fed = RSSIntelligenceCollector(
            source_id="fed_rss",
            feed_url="https://www.federalreserve.gov/feeds/press_all.xml",
            credibility_tier=CredibilityTier.T1_OFFICIAL,
            client=client,
            rate_limiter=RateLimiter(min_interval_seconds=0),
        )
        all_fed = await fed.collect(limit=10)
        assert len(all_fed) == 2
        assert all_fed[0].credibility_tier == CredibilityTier.T1_OFFICIAL
        assert all_fed[0].source_type == "rss"
        assert all_fed[0].published_at == datetime(2026, 12, 17, 19, 0, tzinfo=timezone.utc)
        assert all_fed[0].ingested_at.tzinfo == timezone.utc
        assert len(all_fed[0].content_hash) == 64

        filtered = await fed.collect(query="fomc", limit=10)
        assert len(filtered) == 1
        assert "FOMC" in filtered[0].title

        cnbc = RSSIntelligenceCollector(
            source_id="cnbc_rss",
            feed_url="https://www.cnbc.com/id/100003114/device/rss/rss.html",
            credibility_tier=CredibilityTier.T2_MEDIA,
            client=client,
            rate_limiter=RateLimiter(min_interval_seconds=0),
        )
        cnbc_items = await cnbc.collect(limit=5)
        assert len(cnbc_items) == 1
        assert cnbc_items[0].credibility_tier == CredibilityTier.T2_MEDIA
        assert cnbc_items[0].published_at == datetime(2026, 12, 17, 15, 45, tzinfo=timezone.utc)


async def test_rss_collector_identifies_itself_instead_of_default_httpx_agent() -> None:
    """CNBC returns 403 to the default python-httpx User-Agent (observed 2026-12-17)."""
    agents: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        agents.append(request.headers.get("User-Agent", ""))
        if agents[-1].startswith("python-httpx"):
            return httpx.Response(403, text="<html>Forbidden</html>")
        return httpx.Response(200, text=CNBC_ATOM_XML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cnbc = RSSIntelligenceCollector(
            source_id="cnbc_rss",
            feed_url="https://www.cnbc.com/id/100003114/device/rss/rss.html",
            credibility_tier=CredibilityTier.T2_MEDIA,
            client=client,
            rate_limiter=RateLimiter(min_interval_seconds=0),
        )
        items = await cnbc.collect(limit=5)
    assert len(items) == 1
    assert agents == ["FinancialHub/0.1 (RSS reader)"]


async def test_rss_collector_limit_zero_returns_empty() -> None:
    """Adversarial boundary test: limit=0 must return zero items, not 1."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=FED_RSS_XML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fed = RSSIntelligenceCollector(
            source_id="fed_rss",
            feed_url="https://www.federalreserve.gov/feeds/press_all.xml",
            credibility_tier=CredibilityTier.T1_OFFICIAL,
            client=client,
            rate_limiter=RateLimiter(min_interval_seconds=0),
        )
        items = await fed.collect(limit=0)
        assert items == []


async def test_eodhd_news_collector_unconfigured_and_normalization() -> None:
    unconfigured = EODHDNewsCollector(api_key="")
    with pytest.raises(ProviderUnavailableError, match="EODHD_API_KEY"):
        await unconfigured.collect()

    captured_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.append(dict(request.url.params))
        return httpx.Response(
            200,
            json=[
                {
                    "title": "Apple beats quarterly revenue consensus",
                    "link": "https://eodhd.com/news/1",
                    "content": "Services revenue grew 14% YoY.",
                    "date": "2026-12-17T12:00:00+00:00",
                    "symbols": ["aapl.us", "NOT_A_VALID_SYMBOL"],
                    "sentiment": {"polarity": 1.8},
                },
                {
                    "title": "Global PMI stabilizes",
                    "link": "https://eodhd.com/news/2",
                    "content": "Manufacturing rebounds modestly.",
                    "date": "2026-12-17T11:00:00Z",
                    "symbols": [],
                    "sentiment": {"polarity": -2.4},
                },
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        collector = EODHDNewsCollector(
            api_key="test-eodhd-token",
            client=client,
            rate_limiter=RateLimiter(min_interval_seconds=0),
        )
        items = await collector.collect(query="AAPL.US", limit=10)
        assert len(items) == 2
        assert captured_params[0]["s"] == "AAPL.US"
        assert items[0].credibility_tier == CredibilityTier.T2_MEDIA
        assert items[0].related_symbols == ["AAPL.US"]
        assert items[0].category == "ticker"
        assert items[0].sentiment_score == 1.0  # clamped to [-1, 1]
        assert items[0].published_at == datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)

        assert items[1].related_symbols == []
        assert items[1].category == "macro"
        assert items[1].sentiment_score == -1.0


async def test_sina_7x24_collector_converts_cst_plus_8_to_utc_across_midnight() -> None:
    long_text = "【央行】" + "货币政策保持稳健中性，维护市场流动性合理充裕。" * 10  # lang-exempt: Chinese source payload fixture

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "data": {
                        "feed": {
                            "list": [
                                {
                                    "rich_text": long_text,
                                    "create_time": "2026-12-17 14:20:00",
                                    "docurl": "https://finance.sina.com.cn/7x24/1",
                                },
                                {
                                    # 02:30 CST on Dec 17 -> 18:30 UTC on Dec 16
                                    "rich_text": "美股收盘涨跌不一，科技股领涨",  # lang-exempt: Chinese source payload fixture
                                    "create_time": "2026-12-17 02:30:00",
                                    "docurl": "",
                                },
                                {
                                    "rich_text": "   ",
                                    "create_time": "2026-12-17 01:00:00",
                                },
                            ]
                        }
                    }
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sina = Sina7x24Collector(client=client, rate_limiter=RateLimiter(min_interval_seconds=0))
        items = await sina.collect(limit=10)
        assert len(items) == 2
        assert items[0].credibility_tier == CredibilityTier.T2_MEDIA
        assert items[0].published_at == datetime(2026, 12, 17, 6, 20, tzinfo=timezone.utc)
        assert len(items[0].title) == 120
        assert items[0].raw_text == long_text

        # Midnight boundary crossing check (CST -> previous UTC day)
        assert items[1].published_at == datetime(2026, 12, 16, 18, 30, tzinfo=timezone.utc)
        assert items[1].url is None

        # Query filter
        filtered = await sina.collect(query="科技股", limit=10)  # lang-exempt: Chinese source payload fixture
        assert len(filtered) == 1
        assert "科技股" in filtered[0].raw_text  # lang-exempt: Chinese source payload fixture


async def test_hacker_news_collector_t3_social_and_fallback_url() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "objectID": "999001",
                        "title": "Ask HN: How are AI inference costs changing?",
                        "url": None,
                        "story_text": "Curious about self-hosted vs API costs.",
                        "created_at": "2026-12-17T08:15:30Z",
                    },
                    {
                        "objectID": "999002",
                        "title": "Fed rate decision discussion",
                        "url": "https://example.com/fed",
                        "story_text": None,
                        "created_at": "2026-12-17T07:00:00Z",
                    },
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        hn = HackerNewsCollector(client=client, rate_limiter=RateLimiter(min_interval_seconds=0))
        items = await hn.collect(query="AI", limit=5)
        assert len(items) == 2
        assert all(i.credibility_tier == CredibilityTier.T3_SOCIAL for i in items)
        assert items[0].url == "https://news.ycombinator.com/item?id=999001"
        assert items[0].published_at == datetime(2026, 12, 17, 8, 15, 30, tzinfo=timezone.utc)
        assert items[1].url == "https://example.com/fed"
        assert items[1].raw_text == "Fed rate decision discussion"


ZHIHU_HOT_PAYLOAD = {
    "Code": 0,
    "Message": "success",
    "Data": {
        "Total": 2,
        "Items": [
            {
                "Title": "如何看待 2026 年美联储利率路径？",  # lang-exempt: Chinese source payload fixture
                "Url": "https://www.zhihu.com/question/123456",
                "ThumbnailUrl": "",
                "Summary": "多位经济学家预计年内维持谨慎立场。",  # lang-exempt: Chinese source payload fixture
            },
            {"Title": "", "Url": "https://www.zhihu.com/question/0", "ThumbnailUrl": "", "Summary": ""},
        ],
    },
}

ZHIHU_SEARCH_PAYLOAD = {
    "Code": 0,
    "Message": "success",
    "Data": {
        "HasMore": False,
        "SearchHashId": "abc",
        "Items": [
            {
                "Title": "<em>AAPL</em> 财报解读",  # lang-exempt: Chinese source payload fixture
                "ContentType": "Answer",
                "ContentID": "1",
                "ContentText": "服务收入增长，<em>AAPL</em> 估值讨论。",  # lang-exempt: Chinese source payload fixture
                "Url": "https://www.zhihu.com/answer/1",
                "EditTime": 1765965600,
                "AuthorName": "user",
            }
        ],
    },
}


class _Clock:
    def __init__(self, start: float) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def _zhihu(handler, clock: _Clock, **kwargs) -> ZhihuOpenPlatformCollector:
    return ZhihuOpenPlatformCollector(
        access_secret="test-zhihu-secret",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        rate_limiter=RateLimiter(min_interval_seconds=0),
        clock=clock,
        **kwargs,
    )


async def test_zhihu_collector_unconfigured_error() -> None:
    unconfigured = ZhihuOpenPlatformCollector(access_secret="")
    with pytest.raises(ProviderUnavailableError, match="ZHIHU_ACCESS_SECRET"):
        await unconfigured.collect()


async def test_zhihu_hot_list_over_http_with_bearer_and_timestamp() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ZHIHU_HOT_PAYLOAD)

    clock = _Clock(1765965600.0)
    zhihu = _zhihu(handler, clock)
    items = await zhihu.collect(limit=50)

    assert len(seen) == 1
    req = seen[0]
    assert req.url.host == "developer.zhihu.com" and req.url.path == "/api/v1/content/hot_list"
    assert req.url.params["Limit"] == "30"  # capped at the API maximum
    assert req.headers["Authorization"] == "Bearer test-zhihu-secret"
    assert req.headers["X-Request-Timestamp"] == "1765965600"
    assert "test-zhihu-secret" not in str(req.url)

    assert len(items) == 1  # empty title skipped
    assert items[0].source_id == "zhihu_open"
    assert items[0].credibility_tier == CredibilityTier.T3_SOCIAL
    assert items[0].raw_text.startswith("多位经济学家")  # lang-exempt: Chinese source payload fixture
    assert items[0].published_at == datetime.fromtimestamp(1765965600, tz=timezone.utc)


async def test_zhihu_search_uses_symbol_code_and_strips_highlights() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=ZHIHU_SEARCH_PAYLOAD)

    zhihu = _zhihu(handler, _Clock(1765965600.0))
    items = await zhihu.collect(query="AAPL.US", limit=20)
    assert seen[0].url.path == "/api/v1/content/zhihu_search"
    assert seen[0].url.params["Query"] == "AAPL"
    assert seen[0].url.params["Count"] == "10"
    assert len(items) == 1
    assert "<em>" not in items[0].title and "<em>" not in items[0].raw_text
    assert items[0].published_at == datetime.fromtimestamp(1765965600, tz=timezone.utc)
    assert items[0].url == "https://www.zhihu.com/answer/1"


async def test_zhihu_quota_guards_throttle_hot_list_and_daily_search_budget() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("hot_list"):
            return httpx.Response(200, json=ZHIHU_HOT_PAYLOAD)
        return httpx.Response(200, json=ZHIHU_SEARCH_PAYLOAD)

    clock = _Clock(1765965600.0)
    zhihu = _zhihu(handler, clock, hot_min_interval_seconds=1800, search_daily_budget=2)

    assert len(await zhihu.collect()) == 1
    clock.now += 600
    assert await zhihu.collect() == []  # within 30 min: skipped without a request
    clock.now += 1200
    assert len(await zhihu.collect()) == 1
    assert sum(p.endswith("hot_list") for p in calls) == 2

    assert len(await zhihu.collect(query="NVDA.US")) == 1
    assert len(await zhihu.collect(query="TSLA.US")) == 1
    assert await zhihu.collect(query="MSFT.US") == []  # daily budget of 2 used up
    assert sum(p.endswith("zhihu_search") for p in calls) == 2
    clock.now += 86400  # next UTC day resets the budget
    assert len(await zhihu.collect(query="MSFT.US")) == 1


async def test_zhihu_api_error_code_raises_without_leaking_secret() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Code": 20001, "Message": "invalid access secret", "Data": None})

    zhihu = _zhihu(handler, _Clock(1765965600.0))
    with pytest.raises(ProviderUnavailableError) as excinfo:
        await zhihu.collect()
    assert "authentication failed" in str(excinfo.value)
    assert "test-zhihu-secret" not in str(excinfo.value)


def test_default_pipeline_mounts_zhihu_only_with_access_secret() -> None:
    from backend.core.config import Settings
    from backend.providers.news.pipeline import build_default_pipeline

    def zhihu_collectors(secret: str) -> list[ZhihuOpenPlatformCollector]:
        settings = Settings(database_url="sqlite+aiosqlite:///:memory:", zhihu_access_secret=secret)
        pipeline = build_default_pipeline(DatabaseManager(settings.database_url), settings)
        return [c for c in pipeline.collectors if isinstance(c, ZhihuOpenPlatformCollector)]

    assert zhihu_collectors("") == []
    mounted = zhihu_collectors("configured-secret")
    assert len(mounted) == 1
    # Regression: the collector is usable as built (it used to require a CLI path that was never set).
    assert mounted[0].access_secret == "configured-secret"


async def test_wave1_collectors_end_to_end_in_intelligence_pipeline() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "federalreserve.gov" in url:
            return httpx.Response(200, text=FED_RSS_XML)
        if "cnbc.com" in url:
            return httpx.Response(200, text=CNBC_ATOM_XML)
        if "eodhd.com/api/news" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "title": "EODHD Market Wrap",
                        "link": "https://eodhd.com/news/wrap",
                        "content": "Broad rally.",
                        "date": "2026-12-17T16:00:00Z",
                        "symbols": ["AAPL.US"],
                    }
                ],
            )
        if "zhibo.sina.com.cn" in url:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "data": {
                            "feed": {
                                "list": [
                                    {
                                        "rich_text": "快讯：离岸人民币走强",  # lang-exempt: Chinese source payload fixture
                                        "create_time": "2026-12-17 16:00:00",
                                        "docurl": "https://finance.sina.com.cn/7x24/99",
                                    }
                                ]
                            }
                        }
                    }
                },
            )
        if "developer.zhihu.com" in url:
            return httpx.Response(200, json=ZHIHU_HOT_PAYLOAD)
        if "hn.algolia.com" in url:
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "objectID": "777",
                            "title": "Local LLM quant research",
                            "url": "https://example.org/llm",
                            "created_at": "2026-12-17T13:00:00Z",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.init_db()
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            collectors = [
                RSSIntelligenceCollector(
                    source_id="fed_rss",
                    feed_url="https://www.federalreserve.gov/feeds/press_all.xml",
                    credibility_tier=CredibilityTier.T1_OFFICIAL,
                    client=client,
                    rate_limiter=RateLimiter(min_interval_seconds=0),
                ),
                RSSIntelligenceCollector(
                    source_id="cnbc_rss",
                    feed_url="https://www.cnbc.com/id/100003114/device/rss/rss.html",
                    credibility_tier=CredibilityTier.T2_MEDIA,
                    client=client,
                    rate_limiter=RateLimiter(min_interval_seconds=0),
                ),
                EODHDNewsCollector(
                    api_key="test-key",
                    client=client,
                    rate_limiter=RateLimiter(min_interval_seconds=0),
                ),
                Sina7x24Collector(
                    client=client,
                    rate_limiter=RateLimiter(min_interval_seconds=0),
                ),
                HackerNewsCollector(
                    client=client,
                    rate_limiter=RateLimiter(min_interval_seconds=0),
                ),
                ZhihuOpenPlatformCollector(
                    access_secret="test-zhihu-secret",
                    client=client,
                    rate_limiter=RateLimiter(min_interval_seconds=0),
                    hot_min_interval_seconds=0,
                ),
            ]

            pipeline = IntelligencePipeline(db=db, collectors=collectors)
            s1 = await pipeline.run_once(limit_per_source=5)
            assert all(r.status == "ok" for r in s1.reports)
            assert s1.items_persisted == 7
            assert s1.duplicates_skipped == 0

            # Second run must be 100% deduplicated
            s2 = await pipeline.run_once(limit_per_source=5)
            assert s2.items_persisted == 0
            assert s2.duplicates_skipped == 7

            stored = await pipeline.query_items(limit=50)
            tiers_present = {it.credibility_tier for it in stored}
            assert tiers_present == {
                CredibilityTier.T1_OFFICIAL,
                CredibilityTier.T2_MEDIA,
                CredibilityTier.T3_SOCIAL,
            }
            assert all(it.published_at.tzinfo == timezone.utc for it in stored)
            assert all(it.ingested_at.tzinfo == timezone.utc for it in stored)
    finally:
        await db.close()
