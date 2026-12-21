"""Article Text fetch step run by the resident worker after ingestion (REQ-FH-040).

For Intelligence Items from the configured sources whose raw_text is short (RSS summaries,
flash headlines), download the article page and store its main text separately from the
ingested row. Rules enforced here, deterministically:

- only the worker calls this; no API route imports it (REQ-FH-018);
- robots.txt is honoured for the article URL; a disallowed page is never requested;
- at most one request per domain every DOMAIN_INTERVAL_SECONDS, robots.txt included;
- FETCH_TIMEOUT_SECONDS per page and MAX_RESPONSE_BYTES per response;
- main-text extraction is deterministic (trafilatura), never the LLM Gateway;
- extracted text under MIN_ARTICLE_TEXT_CHARS counts as empty_or_paywalled (teaser or stub);
- stored text is cut to MAX_FULL_TEXT_CHARS; raw_text and content_hash are never touched.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable, Sequence
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from sqlalchemy import func, select

from backend.storage.database import (
    ArticleTextStatus,
    DatabaseManager,
    IntelligenceArticleTextORM,
    IntelligenceItemORM,
)

__all__ = ["ArticleTextFetcher", "ArticleTextRunReport", "ArticleTextStatus", "extract_main_text"]

logger = logging.getLogger(__name__)

ARTICLE_TEXT_MIN_RAW_CHARS = 500
DOMAIN_INTERVAL_SECONDS = 5.0
FETCH_TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_FULL_TEXT_CHARS = 50_000
# Extracted text shorter than this is a paywall/consent stub or teaser, not an article body.
MIN_ARTICLE_TEXT_CHARS = 200
DEFAULT_BATCH_LIMIT = 40
ARTICLE_USER_AGENT = "FinancialHub/0.1 (article text reader)"
ROBOTS_AGENT_TOKEN = "FinancialHub"


class _ResponseTooLarge(Exception):
    pass


def extract_main_text(html: str) -> str:
    """Deterministic main-text extraction; returns '' when no article body is found."""
    import trafilatura

    text = trafilatura.extract(
        html,
        include_comments=False,
        include_tables=False,
        include_images=False,
        favor_precision=True,
        deduplicate=True,
    )
    return (text or "").strip()


@dataclass
class ArticleTextRunReport:
    attempted: int = 0
    status_counts: dict[str, int] = field(default_factory=dict)


class ArticleTextFetcher:
    """Fetch and store article page text for short Intelligence Items (REQ-FH-040)."""

    def __init__(
        self,
        db: DatabaseManager,
        sources: Sequence[str],
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        batch_limit: int = DEFAULT_BATCH_LIMIT,
        extractor: Callable[[str], str] = extract_main_text,
    ) -> None:
        self.db = db
        self.sources = tuple(dict.fromkeys(s.strip() for s in sources if s and s.strip()))
        self._client = client
        self._clock = clock
        self._sleep = sleep
        self.batch_limit = batch_limit
        self._extractor = extractor
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}

    async def pending_items(self) -> list[tuple[str, str]]:
        """(content_hash, url) of items from the configured sources still lacking a fetch row."""
        if not self.sources:
            return []
        async with self.db.session_factory() as session:
            fetched = select(IntelligenceArticleTextORM.content_hash)
            stmt = (
                select(IntelligenceItemORM.content_hash, IntelligenceItemORM.url)
                .where(IntelligenceItemORM.source_id.in_(self.sources))
                .where(IntelligenceItemORM.url.is_not(None))
                .where(func.length(IntelligenceItemORM.raw_text) < ARTICLE_TEXT_MIN_RAW_CHARS)
                .where(IntelligenceItemORM.content_hash.not_in(fetched))
                .order_by(IntelligenceItemORM.ingested_at.desc(), IntelligenceItemORM.id.desc())
                .limit(self.batch_limit)
            )
            return [(h, u) for h, u in (await session.execute(stmt)).all() if u]

    async def run_pending(self) -> ArticleTextRunReport:
        report = ArticleTextRunReport()
        for content_hash, url in await self.pending_items():
            status, text = await self.fetch_article(url)
            report.attempted += 1
            report.status_counts[status.value] = report.status_counts.get(status.value, 0) + 1
            async with self.db.session_factory() as session:
                session.add(
                    IntelligenceArticleTextORM(
                        content_hash=content_hash,
                        full_text=text,
                        full_text_status=status.value,
                        full_text_fetched_at=datetime.now(timezone.utc),
                    )
                )
                await session.commit()
        return report

    async def fetch_article(self, url: str) -> tuple[ArticleTextStatus, str]:
        """Fetch one article page; any error becomes a status, never an exception."""
        try:
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                return ArticleTextStatus.FAILED, ""
            if not await self._robots_allows(url):
                return ArticleTextStatus.BLOCKED_BY_ROBOTS, ""
            html = await self._get_capped(url)
        except Exception as exc:  # network, HTTP status, size cap, timeout
            logger.info("Article text fetch failed for %s: %s", urlsplit(url).netloc, type(exc).__name__)
            return ArticleTextStatus.FAILED, ""
        try:
            text = self._extractor(html)
        except Exception as exc:
            logger.info("Article text extraction failed: %s", type(exc).__name__)
            return ArticleTextStatus.FAILED, ""
        if len(text) < MIN_ARTICLE_TEXT_CHARS:
            return ArticleTextStatus.EMPTY_OR_PAYWALLED, ""
        return ArticleTextStatus.OK, text[:MAX_FULL_TEXT_CHARS]

    async def _wait_for_domain(self, host: str) -> None:
        last = self._last_request.get(host)
        if last is not None:
            wait = last + DOMAIN_INTERVAL_SECONDS - self._clock()
            if wait > 0:
                await self._sleep(wait)
        self._last_request[host] = self._clock()

    async def _robots_allows(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self._robots[origin] = await self._load_robots(origin)
        parser = self._robots[origin]
        if parser is None:
            return False
        return parser.can_fetch(ROBOTS_AGENT_TOKEN, url)

    async def _load_robots(self, origin: str) -> RobotFileParser | None:
        """Parsed robots.txt; a missing file (4xx) allows all, an unreachable one (5xx/network) blocks."""
        parser = RobotFileParser()
        try:
            body = await self._get_capped(f"{origin}/robots.txt", allow_client_error=True)
        except Exception:
            return None
        parser.parse((body or "").splitlines())
        return parser

    async def _get_capped(self, url: str, *, allow_client_error: bool = False) -> str | None:
        await self._wait_for_domain(urlsplit(url).netloc.lower())
        return await asyncio.wait_for(self._stream(url, allow_client_error), timeout=FETCH_TIMEOUT_SECONDS)

    async def _stream(self, url: str, allow_client_error: bool) -> str | None:
        headers = {"User-Agent": ARTICLE_USER_AGENT}
        if self._client is not None:
            return await self._read(self._client, url, headers, allow_client_error)
        async with httpx.AsyncClient(timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=True) as client:
            return await self._read(client, url, headers, allow_client_error)

    @staticmethod
    async def _read(
        client: httpx.AsyncClient, url: str, headers: dict[str, str], allow_client_error: bool
    ) -> str | None:
        async with client.stream("GET", url, headers=headers) as resp:
            if allow_client_error and 400 <= resp.status_code < 500:
                return ""
            resp.raise_for_status()
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                raise _ResponseTooLarge(declared)
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise _ResponseTooLarge(str(total))
                chunks.append(chunk)
            raw = b"".join(chunks)
            encoding = resp.charset_encoding or "utf-8"
            return raw.decode(encoding, errors="replace")
