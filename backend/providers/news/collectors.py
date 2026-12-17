"""Wave 1 Intelligence Collectors across T1_OFFICIAL, T2_MEDIA, and T3_SOCIAL (REQ-FH-009).

Collectors:
- RSSIntelligenceCollector: Fed/ECB (T1_OFFICIAL) and CNBC/IMF/BIS (T2_MEDIA)
- EODHDNewsCollector: US/global financial news + sentiment (T2_MEDIA)
- Sina7x24Collector: Real-time Chinese financial/policy wire (T2_MEDIA)
- HackerNewsCollector: Algolia API tech/AI/macro discussions (T3_SOCIAL)
- ZhihuOpenPlatformCollector: Official Zhihu CLI/API viewpoints & hotspots (T3_SOCIAL)
"""

from __future__ import annotations

import asyncio
import json
import os
from calendar import timegm
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable

import feedparser
import httpx

from backend.core.models import CanonicalSymbol, CredibilityTier, IntelligenceItem
from backend.providers.base import (
    BaseIntelligenceCollector,
    CircuitBreaker,
    ProviderUnavailableError,
    RateLimiter,
)

CST_TZ = timezone(timedelta(hours=8))


def _parse_datetime_utc(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(timezone.utc)
    text = raw.strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return datetime.now(timezone.utc)


class RSSIntelligenceCollector(BaseIntelligenceCollector):
    """Generic RSS/Atom collector supporting T1_OFFICIAL (Fed/ECB) and T2_MEDIA (CNBC/IMF/BIS)."""

    source_type = "rss"

    def __init__(
        self,
        *,
        source_id: str,
        feed_url: str,
        credibility_tier: CredibilityTier,
        category: str = "macro",
        client: httpx.AsyncClient | None = None,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, circuit_breaker=circuit_breaker)
        self.source_id = source_id
        self.feed_url = feed_url
        self.credibility_tier = credibility_tier
        self.category = category
        self._client = client

    async def collect(self, query: str | None = None, limit: int = 20) -> list[IntelligenceItem]:
        if limit <= 0:
            return []
        if self._client is not None:
            resp = await self._client.get(self.feed_url)
            resp.raise_for_status()
            xml_text = resp.text
        else:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(self.feed_url)
                resp.raise_for_status()
                xml_text = resp.text

        parsed = feedparser.parse(xml_text)
        items: list[IntelligenceItem] = []
        q_lower = query.lower().strip() if query else None

        for entry in parsed.entries:
            title = str(entry.get("title") or "").strip()
            summary = str(entry.get("summary") or entry.get("description") or "").strip()
            if not title:
                continue
            if q_lower and q_lower not in title.lower() and q_lower not in summary.lower():
                continue

            if entry.get("published_parsed"):
                published_at = datetime.fromtimestamp(timegm(entry["published_parsed"]), tz=timezone.utc)
            elif entry.get("updated_parsed"):
                published_at = datetime.fromtimestamp(timegm(entry["updated_parsed"]), tz=timezone.utc)
            else:
                published_at = _parse_datetime_utc(entry.get("published") or entry.get("updated"))

            items.append(
                IntelligenceItem(
                    source_id=self.source_id,
                    source_type=self.source_type,
                    credibility_tier=self.credibility_tier,
                    title=title,
                    url=entry.get("link"),
                    raw_text=summary,
                    published_at=published_at,
                    category=self.category,
                )
            )
            if len(items) >= limit:
                break
        return items


class EODHDNewsCollector(BaseIntelligenceCollector):
    """EODHD News API collector (T2_MEDIA)."""

    source_id = "eodhd_news"
    source_type = "news_api"
    credibility_tier = CredibilityTier.T2_MEDIA

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.AsyncClient | None = None,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, circuit_breaker=circuit_breaker)
        self.api_key = api_key.strip()
        self._client = client

    async def collect(self, query: str | None = None, limit: int = 20) -> list[IntelligenceItem]:
        if not self.api_key:
            raise ProviderUnavailableError("EODHD_API_KEY is not configured.")
        params: dict[str, Any] = {"api_token": self.api_key, "fmt": "json", "limit": limit}
        if query:
            params["s"] = query
        url = "https://eodhd.com/api/news"
        if self._client is not None:
            resp = await self._client.get(url, params=params)
            resp.raise_for_status()
            payload = resp.json()
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                payload = resp.json()

        if not isinstance(payload, list):
            return []

        items: list[IntelligenceItem] = []
        for row in payload[:limit]:
            title = str(row.get("title") or "").strip()
            if not title:
                continue
            symbols: list[str] = []
            for sym in row.get("symbols") or []:
                try:
                    norm_sym = str(CanonicalSymbol.normalize(str(sym)))
                    if norm_sym not in symbols:
                        symbols.append(norm_sym)
                except ValueError:
                    continue
            sentiment_val = None
            sent_obj = row.get("sentiment")
            if isinstance(sent_obj, dict) and sent_obj.get("polarity") is not None:
                pol = float(sent_obj["polarity"])
                sentiment_val = max(-1.0, min(1.0, pol))

            items.append(
                IntelligenceItem(
                    source_id=self.source_id,
                    source_type=self.source_type,
                    credibility_tier=self.credibility_tier,
                    title=title,
                    url=row.get("link"),
                    raw_text=str(row.get("content") or ""),
                    published_at=_parse_datetime_utc(row.get("date")),
                    related_symbols=symbols,
                    category="ticker" if symbols else "macro",
                    sentiment_score=sentiment_val,
                )
            )
        return items


class Sina7x24Collector(BaseIntelligenceCollector):
    """Sina Finance 7x24 Chinese real-time financial & policy wire (T2_MEDIA)."""

    source_id = "sina_7x24"
    source_type = "news_api"
    credibility_tier = CredibilityTier.T2_MEDIA
    feed_url = "https://zhibo.sina.com.cn/api/zhibo/feed"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, circuit_breaker=circuit_breaker)
        self._client = client

    async def collect(self, query: str | None = None, limit: int = 20) -> list[IntelligenceItem]:
        if limit <= 0:
            return []
        params = {"page": 1, "page_size": limit, "zhibo_id": 152}
        if self._client is not None:
            resp = await self._client.get(self.feed_url, params=params)
            resp.raise_for_status()
            payload = resp.json()
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(self.feed_url, params=params)
                resp.raise_for_status()
                payload = resp.json()

        entries = payload.get("result", {}).get("data", {}).get("feed", {}).get("list", [])
        q_lower = query.lower().strip() if query else None
        items: list[IntelligenceItem] = []

        for row in entries:
            text = str(row.get("rich_text") or "").strip()
            if not text:
                continue
            if q_lower and q_lower not in text.lower():
                continue

            # Sina create_time is China Standard Time (UTC+8), e.g. "2026-12-17 14:20:00"
            raw_time = str(row.get("create_time") or "").strip()
            try:
                dt_cst = datetime.strptime(raw_time, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CST_TZ)
                published_at = dt_cst.astimezone(timezone.utc)
            except ValueError:
                published_at = datetime.now(timezone.utc)

            title = text[:120]
            items.append(
                IntelligenceItem(
                    source_id=self.source_id,
                    source_type=self.source_type,
                    credibility_tier=self.credibility_tier,
                    title=title,
                    url=row.get("docurl") or None,
                    raw_text=text,
                    published_at=published_at,
                    category="macro",
                )
            )
            if len(items) >= limit:
                break
        return items


class HackerNewsCollector(BaseIntelligenceCollector):
    """Hacker News Algolia API collector for US tech/AI/macro sentiment (T3_SOCIAL)."""

    source_id = "hacker_news"
    source_type = "social"
    credibility_tier = CredibilityTier.T3_SOCIAL
    endpoint = "https://hn.algolia.com/api/v1/search_by_date"

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, circuit_breaker=circuit_breaker)
        self._client = client

    async def collect(self, query: str | None = None, limit: int = 20) -> list[IntelligenceItem]:
        params = {
            "query": query or "economy OR Fed OR stock OR AI",
            "tags": "story",
            "hitsPerPage": limit,
        }
        if self._client is not None:
            resp = await self._client.get(self.endpoint, params=params)
            resp.raise_for_status()
            payload = resp.json()
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(self.endpoint, params=params)
                resp.raise_for_status()
                payload = resp.json()

        items: list[IntelligenceItem] = []
        for hit in payload.get("hits", [])[:limit]:
            title = str(hit.get("title") or "").strip()
            if not title:
                continue
            url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"
            items.append(
                IntelligenceItem(
                    source_id=self.source_id,
                    source_type=self.source_type,
                    credibility_tier=self.credibility_tier,
                    title=title,
                    url=url,
                    raw_text=str(hit.get("story_text") or title),
                    published_at=_parse_datetime_utc(hit.get("created_at")),
                    category="social",
                )
            )
        return items


class ZhihuOpenPlatformCollector(BaseIntelligenceCollector):
    """Zhihu Open Platform collector via official CLI or injected runner (T3_SOCIAL)."""

    source_id = "zhihu_open"
    source_type = "social"
    credibility_tier = CredibilityTier.T3_SOCIAL

    def __init__(
        self,
        *,
        cli_path: str = "",
        access_secret: str = "",
        runner: Callable[[list[str]], dict[str, Any]] | None = None,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        super().__init__(rate_limiter=rate_limiter, circuit_breaker=circuit_breaker)
        self.cli_path = cli_path.strip()
        self.access_secret = access_secret.strip()
        self._runner = runner

    async def collect(self, query: str | None = None, limit: int = 20) -> list[IntelligenceItem]:
        if self._runner is None and not (self.cli_path and self.access_secret):
            raise ProviderUnavailableError(
                "ZhihuOpenPlatformCollector requires configured cli_path + ZHIHU_ACCESS_SECRET."
            )

        args = (
            ["search", "zhihu", "--query", query, "--count", str(limit)]
            if query
            else ["hot", "--limit", str(limit)]
        )
        payload = await self._invoke(args)
        records = payload.get("Data") or payload.get("data") or payload.get("items") or []
        if not isinstance(records, list):
            return []

        items: list[IntelligenceItem] = []
        for rec in records[:limit]:
            title = str(rec.get("Title") or rec.get("title") or "").strip()
            if not title:
                continue
            body = str(rec.get("ContentText") or rec.get("Excerpt") or rec.get("summary") or title)
            url = rec.get("Url") or rec.get("url")
            ts_raw = rec.get("CreatedTime") or rec.get("published_at")
            if isinstance(ts_raw, (int, float)):
                epoch = ts_raw / 1000.0 if abs(ts_raw) > 1e11 else ts_raw
                published_at = datetime.fromtimestamp(epoch, tz=timezone.utc)
            else:
                published_at = _parse_datetime_utc(str(ts_raw) if ts_raw else None)

            items.append(
                IntelligenceItem(
                    source_id=self.source_id,
                    source_type=self.source_type,
                    credibility_tier=self.credibility_tier,
                    title=title,
                    url=url,
                    raw_text=body,
                    published_at=published_at,
                    category="social",
                )
            )
        return items

    async def _invoke(self, args: list[str]) -> dict[str, Any]:
        if self._runner is not None:
            return self._runner(args)

        env = {**os.environ}
        if self.access_secret:
            env["ZHIHU_ACCESS_SECRET"] = self.access_secret
        proc = await asyncio.create_subprocess_exec(
            self.cli_path,
            *args,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise ProviderUnavailableError(
                f"Zhihu CLI exited with code {proc.returncode}: {stderr.decode('utf-8', errors='ignore')}"
            )
        return json.loads(stdout.decode("utf-8"))
