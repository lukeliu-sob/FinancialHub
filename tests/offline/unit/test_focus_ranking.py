"""Offline tests for REQ-FH-024: deterministic Focus Items (TF-IDF + SimHash, no LLM)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from backend.api.app import create_app
from backend.core.config import Settings
from backend.core.focus import (
    FOCUS_MAX_ITEMS,
    FOCUS_SCORE_THRESHOLD,
    FOCUS_WINDOW,
    SIMHASH_MAX_DISTANCE,
    build_profile,
    hamming,
    rank_focus_items,
    simhash64,
)
from backend.core.models import AssetClass, CredibilityTier, InstrumentRecord, IntelligenceItem
from backend.providers.base import BaseMarketProvider
from backend.providers.catalog.sources import BaseCatalogSource
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager, IntelligenceItemORM
from backend.storage.instrument_catalog import InstrumentCatalog
from backend.storage.market_store import ReadThroughStore
from backend.storage.watchlist_store import WatchlistStore

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
FILLER = (
    "Markets were mixed on Tuesday as investors weighed central bank comments, bond yields and oil prices. "
    "Traders also watched currency moves and upcoming economic data releases this week."
)
PROFILES = [
    build_profile("NVDA.US", "NVIDIA Corporation"),
    build_profile("TSLA.US", "Tesla Inc"),
    build_profile("AAPL.US", "Apple Inc."),
]


def _item(
    title: str,
    text: str = "",
    *,
    source: str = "src_a",
    tier: CredibilityTier = CredibilityTier.T2_MEDIA,
    hours_ago: float = 2.0,
    related: list[str] | None = None,
    url: str | None = None,
) -> IntelligenceItem:
    return IntelligenceItem(
        source_id=source,
        source_type="rss",
        credibility_tier=tier,
        title=title,
        url=url,
        raw_text=text,
        published_at=NOW - timedelta(hours=hours_ago),
        related_symbols=related or [],
    )


CORPUS = [
    _item("Tesla deliveries beat estimates", "Tesla reported deliveries above expectations, Tesla shares rose."),
    _item("Fed holds rates steady", FILLER, tier=CredibilityTier.T1_OFFICIAL),
    _item("Oil climbs on supply worries", FILLER + " Crude rose two percent."),
    _item("Quarterly results recap", FILLER, related=["AAPL.US"]),
    _item("Nvidia halts AI chip shipments to China", "Statement issued.", source="src_a", related=["NVDA.US"]),
    _item(
        "Nvidia halts AI chip shipments to China!",
        "Statement issued.",
        source="src_b",
        tier=CredibilityTier.T3_SOCIAL,
        related=["NVDA.US"],
    ),
    _item("Nvidia halts AI chip shipments to China", "Statement issued.", source="src_c", hours_ago=80, related=["NVDA.US"]),
    _item("Chip stocks rally; Apple among leaders", FILLER),
]


def test_profile_drops_legal_suffixes() -> None:
    assert build_profile("NVDA.US", "NVIDIA Corporation").terms == ("nvda", "nvidia")
    assert build_profile("AMZN.US", "Amazon.com Inc").terms == ("amzn", "amazon")
    assert build_profile("XYZ.US", None).terms == ("xyz",)


def test_draft_constants_match_requirement() -> None:
    assert FOCUS_WINDOW == timedelta(hours=72)
    assert FOCUS_SCORE_THRESHOLD == 0.05
    assert FOCUS_MAX_ITEMS == 10
    assert SIMHASH_MAX_DISTANCE == 3


def test_relevant_items_pass_and_unrelated_items_do_not() -> None:
    focus = rank_focus_items(CORPUS, PROFILES, now=NOW)
    titles = [f.item.title for f in focus]
    assert "Fed holds rates steady" not in titles
    assert "Oil climbs on supply worries" not in titles

    tagged = next(f for f in focus if f.item.title == "Quarterly results recap")
    assert tagged.score == 1.0 and tagged.symbol == "AAPL.US" and tagged.matched_terms == ("AAPL.US",)

    tesla = next(f for f in focus if f.symbol == "TSLA.US")
    assert FOCUS_SCORE_THRESHOLD <= tesla.score < 1.0
    assert tesla.matched_terms == ("tesla",)

    # REQ-FH-024: an untagged market wrap naming Apple in its headline now qualifies (it scored
    # below the old 0.25 threshold), while unrelated macro items still score 0.
    wrap = next(f for f in focus if f.item.title == "Chip stocks rally; Apple among leaders")
    assert wrap.symbol == "AAPL.US" and "apple" in wrap.matched_terms
    assert FOCUS_SCORE_THRESHOLD <= wrap.score < 0.25

    # Ordered by score descending.
    assert [f.score for f in focus] == sorted((f.score for f in focus), reverse=True)


def test_near_duplicates_collapse_with_source_count_and_window() -> None:
    a = simhash64("Nvidia halts AI chip shipments to China")
    b = simhash64("Nvidia halts AI chip shipments to China!")
    assert a is not None and b is not None and hamming(a, b) <= SIMHASH_MAX_DISTANCE

    focus = rank_focus_items(CORPUS, PROFILES, now=NOW)
    nvidia = [f for f in focus if f.symbol == "NVDA.US"]
    assert len(nvidia) == 1
    assert nvidia[0].source_count == 2  # src_c is outside the 72 h window
    assert nvidia[0].sources == ("src_a", "src_b")
    assert nvidia[0].item.credibility_tier is CredibilityTier.T2_MEDIA  # higher tier kept as representative


def test_tier_then_recency_break_score_ties() -> None:
    items = [
        _item("Report one", related=["AAPL.US"], tier=CredibilityTier.T3_SOCIAL, hours_ago=1),
        _item("Second unrelated headline", related=["AAPL.US"], tier=CredibilityTier.T1_OFFICIAL, hours_ago=5),
        _item("Third distinct story here", related=["AAPL.US"], tier=CredibilityTier.T1_OFFICIAL, hours_ago=2),
    ]
    focus = rank_focus_items(items, PROFILES, now=NOW)
    assert [f.item.title for f in focus] == ["Third distinct story here", "Second unrelated headline", "Report one"]


def test_ranking_is_deterministic_and_capped() -> None:
    many = [_item(f"Distinct story number {i} about markets {i * 7}", related=["TSLA.US"], hours_ago=i % 50) for i in range(30)]
    first = rank_focus_items(CORPUS + many, PROFILES, now=NOW)
    shuffled = list(CORPUS + many)
    random.Random(7).shuffle(shuffled)
    second = rank_focus_items(shuffled, PROFILES, now=NOW)
    assert len(first) == FOCUS_MAX_ITEMS
    assert [(f.item.content_hash, f.score, f.source_count) for f in first] == [
        (f.item.content_hash, f.score, f.source_count) for f in second
    ]
    assert rank_focus_items(CORPUS, [], now=NOW) == []


class _Source(BaseCatalogSource):
    listing_exchange = "NASDAQ"

    async def fetch_instruments(self):
        return [
            InstrumentRecord(symbol="TSLA.US", asset_class=AssetClass.EQUITY, listing_exchange="NASDAQ", name_en="Tesla Inc"),
            InstrumentRecord(symbol="NVDA.US", asset_class=AssetClass.EQUITY, listing_exchange="NASDAQ", name_en="NVIDIA Corporation"),
        ]


class _NoProvider(BaseMarketProvider):
    provider_id = "none"

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        return []

    async def fetch_latest_quote(self, symbol):
        return None

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        return []


class _ExplodingGateway:
    """Any LLM use during focus ranking fails the test (REQ-FH-024: no LLM)."""

    enabled = True
    calls = 0

    async def analyze_with_guardrails(self, *args, **kwargs):
        _ExplodingGateway.calls += 1
        raise AssertionError("LLM must not be used for Focus Items")


@pytest.mark.asyncio
async def test_focus_api_uses_watchlist_without_llm(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'focus.db'}")
    await db.init_db()
    try:
        await InstrumentCatalog(db).sync(_Source())
        await WatchlistStore(db).add("TSLA.US")
        now = datetime.now(timezone.utc)
        async with db.session_factory() as session:
            async with session.begin():
                for idx, (title, text, hours) in enumerate(
                    [
                        ("Tesla deliveries beat estimates", "Tesla shares rose.", 1),
                        ("Fed holds rates steady", FILLER, 1),
                        ("Tesla recall widens", "Tesla recalls vehicles.", 100),
                    ]
                ):
                    session.add(
                        IntelligenceItemORM(
                            source_id="src",
                            source_type="rss",
                            credibility_tier="T2_MEDIA",
                            title=title,
                            raw_text=text,
                            published_at=now - timedelta(hours=hours),
                            ingested_at=now,
                            content_hash=f"h{idx}",
                            related_symbols_json="[]",
                            category="general",
                        )
                    )
        app = create_app(
            Settings(database_url="sqlite+aiosqlite:///:memory:"),
            db=db,
            market_store=ReadThroughStore(db, _NoProvider()),
            pipeline=IntelligencePipeline(db, []),
            llm_gateway=_ExplodingGateway(),
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/v1/watchlist/focus")
            assert resp.status_code == 200
            body = resp.json()
            assert body["window_hours"] == 72 and body["threshold"] == 0.05 and body["max_items"] == 10
            assert [i["card"]["title"] for i in body["items"]] == ["Tesla deliveries beat estimates"]
            first = body["items"][0]
            assert first["symbol"] == "TSLA.US" and first["matched_terms"] == ["tesla"]
            assert first["source_count"] == 1 and first["card"]["credibility_badge"]["code"] == "T2"
        assert _ExplodingGateway.calls == 0
    finally:
        await db.close()
