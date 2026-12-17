"""Unit & integration tests for Beginner View / Pro View and CredibilityTier badges (REQ-FH-010)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend.ai.gateway import LLMGateway
from backend.api.app import create_app
from backend.api.view_models import (
    BeginnerMarketView,
    ProMarketView,
    UIMode,
    badge_for_tier,
    build_market_view,
)
from backend.core.config import Settings
from backend.core.models import (
    CredibilityTier,
    FundamentalSnapshot,
    IntelligenceItem,
    OHLCVBar,
)
from backend.providers.base import BaseMarketProvider
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager
from backend.storage.market_store import ReadThroughStore


def _sample_bars(symbol: str = "AAPL.US", count: int = 30) -> list[OHLCVBar]:
    base = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    bars: list[OHLCVBar] = []
    for idx in range(count):
        price = 170.0 + idx * 0.5
        bars.append(
            OHLCVBar(
                symbol=symbol,
                bar_timestamp=base + timedelta(days=idx),
                open=price - 0.5,
                high=price + 1.0,
                low=price - 1.0,
                close=price,
                adjusted_close=price,
                volume=1_000_000 + idx * 1000,
                source="eodhd",
            )
        )
    return bars


def _sample_intelligence(symbol: str = "AAPL.US") -> list[IntelligenceItem]:
    ts = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    return [
        IntelligenceItem(
            source_id="sec_edgar",
            source_type="official_rss",
            credibility_tier=CredibilityTier.T1_OFFICIAL,
            title="Form 10-Q Filed",
            raw_text="Official quarterly filing.",
            published_at=ts,
            related_symbols=[symbol],
        ),
        IntelligenceItem(
            source_id="reuters_rss",
            source_type="rss",
            credibility_tier=CredibilityTier.T2_MEDIA,
            title="Media coverage of product launch",
            raw_text="Financial media article.",
            published_at=ts,
            related_symbols=[symbol],
        ),
        IntelligenceItem(
            source_id="zhihu_hot",
            source_type="social",
            credibility_tier=CredibilityTier.T3_SOCIAL,
            title="Community discussion",
            raw_text="Retail investors discuss earnings.",
            published_at=ts,
            related_symbols=[symbol],
        ),
    ]


def test_credibility_badges_map_all_tiers_deterministically() -> None:
    t1 = badge_for_tier(CredibilityTier.T1_OFFICIAL)
    t2 = badge_for_tier(CredibilityTier.T2_MEDIA)
    t3 = badge_for_tier(CredibilityTier.T3_SOCIAL)

    assert (t1.code, t1.tone) == ("T1", "verified")
    assert (t2.code, t2.tone) == ("T2", "standard")
    assert (t3.code, t3.tone) == ("T3", "caution")


def test_build_market_view_defaults_to_beginner_with_health_cards_and_badges() -> None:
    bars = _sample_bars("AAPL.US", count=30)
    intel = _sample_intelligence("AAPL.US")
    fundamental = FundamentalSnapshot(
        symbol="AAPL.US",
        filed_at=datetime(2026, 11, 15, 0, 0, tzinfo=timezone.utc),
        pe_ratio=28.5,
        source="sec_edgar",
    )

    view = build_market_view("AAPL.US", bars, intel, fundamental=fundamental)
    assert isinstance(view, BeginnerMarketView)
    assert view.mode == UIMode.BEGINNER.value
    assert view.symbol == "AAPL.US"
    assert view.latest_price == pytest.approx(184.5)
    card_keys = {card.key for card in view.health_cards}
    assert {"trend", "momentum", "risk", "valuation"}.issubset(card_keys)
    badge_codes = [item.credibility_badge.code for item in view.intelligence_feed]
    assert badge_codes == ["T1", "T2", "T3"]


def test_build_market_view_pro_mode_exposes_ohlcv_indicators_and_quant_export() -> None:
    bars = _sample_bars("0700.HK", count=30)
    intel = _sample_intelligence("0700.HK")

    view = build_market_view("0700.HK", bars, intel, mode=UIMode.PRO)
    assert isinstance(view, ProMarketView)
    assert view.mode == UIMode.PRO.value
    assert len(view.bars) == 30
    assert "sma20" in view.indicators
    assert "rsi14" in view.indicators
    assert "macd" in view.indicators
    assert "/api/v1/quant/export?symbol=0700.HK" in view.quant_export_endpoint
    assert [item.credibility_badge.code for item in view.intelligence_feed] == ["T1", "T2", "T3"]


def test_build_market_view_empty_bars_yields_valid_beginner_and_pro_views() -> None:
    beginner = build_market_view("aapl.us", [], [])
    assert isinstance(beginner, BeginnerMarketView)
    assert beginner.symbol == "AAPL.US"
    assert beginner.latest_price is None
    assert beginner.price_change_pct is None
    assert "No cached price history" in beginner.plain_summary
    trend_cards = [c for c in beginner.health_cards if c.key == "trend"]
    assert len(trend_cards) == 1
    assert trend_cards[0].value_display == "Insufficient history"
    assert trend_cards[0].status == "neutral"
    # No momentum/risk card can be computed without closes
    assert {c.key for c in beginner.health_cards} == {"trend"}
    assert beginner.data_timestamp_utc.endswith("Z")

    pro = build_market_view("AAPL.US", [], [], mode=UIMode.PRO)
    assert isinstance(pro, ProMarketView)
    assert pro.latest_price is None
    assert pro.bars == []
    assert pro.indicators["sma20"] == []
    assert pro.indicators["rsi14"] == []
    assert pro.indicators["annualized_volatility"] is None
    assert pro.indicators["max_drawdown"] is None
    assert pro.quant_export_endpoint.startswith("/api/v1/quant/export?symbol=AAPL.US&as_of_ts=")
    # Round-trips through JSON serialization (what the API layer does)
    assert pro.model_dump(mode="json")["mode"] == "pro"


@pytest.mark.asyncio
async def test_api_intelligence_symbol_filter_survives_newer_noise_and_malformed_rows(tmp_path) -> None:
    from backend.storage.database import IntelligenceItemORM

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'intel.db'}"
    db = DatabaseManager(db_url)
    await db.init_db()
    try:
        base = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        targets = [
            IntelligenceItem(
                source_id="sec_edgar",
                source_type="official_rss",
                credibility_tier=CredibilityTier.T1_OFFICIAL,
                title=f"AAPL filing {idx}",
                raw_text="Official filing.",
                published_at=base + timedelta(hours=idx),
                related_symbols=["AAPL.US"],
            )
            for idx in range(2)
        ]
        # 40 newer items for other symbols; a naive "fetch latest N then filter in Python"
        # implementation would never reach the AAPL.US items.
        noise = [
            IntelligenceItem(
                source_id="reuters_rss",
                source_type="rss",
                credibility_tier=CredibilityTier.T2_MEDIA,
                title=f"Noise item {idx}",
                raw_text="Other symbol coverage.",
                published_at=base + timedelta(days=5, minutes=idx),
                related_symbols=["0700.HK" if idx % 2 else "600519.SHG"],
            )
            for idx in range(40)
        ]
        pipeline = IntelligencePipeline(db, [])
        await pipeline.persist_items([*targets, *noise])

        # Malformed rows that still match the SQL LIKE filter and are the newest of all.
        newest = base + timedelta(days=10)
        async with db.session_factory() as session:
            session.add_all(
                [
                    IntelligenceItemORM(
                        source_id="corrupt_tier",
                        source_type="rss",
                        credibility_tier="T9_BOGUS",
                        title="Bad tier row",
                        raw_text="x",
                        published_at=newest,
                        ingested_at=newest,
                        content_hash="corrupt-tier-row",
                        related_symbols_json='["AAPL.US"]',
                    ),
                    IntelligenceItemORM(
                        source_id="corrupt_json",
                        source_type="rss",
                        credibility_tier=CredibilityTier.T2_MEDIA.value,
                        title="Truncated JSON row",
                        raw_text="x",
                        published_at=newest,
                        ingested_at=newest,
                        content_hash="corrupt-json-row",
                        related_symbols_json='["AAPL.US"',
                    ),
                ]
            )
            await session.commit()

        settings = Settings(database_url=db_url, auth_enabled=False, llm_enabled=False)
        app = create_app(settings, db=db, llm_gateway=LLMGateway(enabled=False))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/api/v1/intelligence", params={"symbol": "AAPL.US", "limit": 5})
            bad_resp = await client.get("/api/v1/intelligence", params={"symbol": "NOT_A_SYMBOL"})

        assert resp.status_code == 200
        data = resp.json()
        titles = [item["title"] for item in data["items"]]
        assert data["count"] == 2
        assert set(titles) == {"AAPL filing 0", "AAPL filing 1"}
        assert all(item["related_symbols"] == ["AAPL.US"] for item in data["items"])
        assert all(item["credibility_badge"]["code"] == "T1" for item in data["items"])
        assert bad_resp.status_code == 400
    finally:
        await db.close()


class _FixtureMarketProvider(BaseMarketProvider):
    provider_id = "fixture"

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        return _sample_bars(symbol, count=25)

    async def fetch_latest_quote(self, symbol):
        raise NotImplementedError

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        return []


@pytest.mark.asyncio
async def test_api_market_endpoint_defaults_to_beginner_and_toggles_to_pro(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'views.db'}")
    await db.init_db()
    try:
        store = ReadThroughStore(db, _FixtureMarketProvider())
        pipeline = IntelligencePipeline(db, [])
        await pipeline.persist_items(_sample_intelligence("AAPL.US"))

        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'views.db'}",
            auth_enabled=False,
            llm_enabled=False,
        )
        app = create_app(
            settings,
            db=db,
            market_store=store,
            llm_gateway=LLMGateway(enabled=False),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            default_resp = await client.get("/api/v1/market/AAPL.US")
            pro_resp = await client.get("/api/v1/market/AAPL.US?mode=pro")

        assert default_resp.status_code == 200
        default_data = default_resp.json()
        assert default_data["mode"] == "beginner"
        assert len(default_data["health_cards"]) >= 3
        assert {item["credibility_badge"]["code"] for item in default_data["intelligence_feed"]} == {
            "T1",
            "T2",
            "T3",
        }

        assert pro_resp.status_code == 200
        pro_data = pro_resp.json()
        assert pro_data["mode"] == "pro"
        assert len(pro_data["bars"]) == 25
        assert "sma20" in pro_data["indicators"]
        assert "quant_export_endpoint" in pro_data
    finally:
        await db.close()
