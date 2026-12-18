"""Beginner View and Pro View API view models with CredibilityTier badges (REQ-FH-010).

INDEX and FUTURE instruments get their own Beginner cards (REQ-FH-027)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field

from backend.core.indicators import (
    compute_annualized_volatility,
    compute_macd,
    compute_max_drawdown,
    compute_rsi,
    compute_sma,
    extract_adjusted_closes,
)
from backend.core.futures import front_quarterly_contract
from backend.core.models import (
    AssetClass,
    CanonicalSymbol,
    CredibilityTier,
    FundamentalSnapshot,
    IntelligenceItem,
    OHLCVBar,
)


# REQ-FH-027: asset classes that get trend / volatility / 52-week cards instead of company cards.
LONG_HISTORY_ASSET_CLASSES: frozenset[AssetClass] = frozenset({AssetClass.INDEX, AssetClass.FUTURE})
LONG_HISTORY_DAYS = 400  # calendar days; enough for 252 daily bars
FIFTY_TWO_WEEK_BARS = 252


class UIMode(str, Enum):
    """Vue 3 UI presentation modes aligned with spec/glossary.md."""

    BEGINNER = "beginner"
    PRO = "pro"


class CredibilityBadge(BaseModel):
    """Explicit T1/T2/T3 credibility badge rendered on every intelligence item."""

    model_config = ConfigDict(frozen=True)

    tier: CredibilityTier
    code: Literal["T1", "T2", "T3"]
    label: str
    tone: Literal["verified", "standard", "caution"]


def badge_for_tier(tier: CredibilityTier) -> CredibilityBadge:
    if tier == CredibilityTier.T1_OFFICIAL:
        return CredibilityBadge(
            tier=tier,
            code="T1",
            label="Official / Regulatory",
            tone="verified",
        )
    if tier == CredibilityTier.T2_MEDIA:
        return CredibilityBadge(
            tier=tier,
            code="T2",
            label="Financial Media",
            tone="standard",
        )
    return CredibilityBadge(
        tier=tier,
        code="T3",
        label="Social / Community",
        tone="caution",
    )


class HealthCard(BaseModel):
    """Plain-language financial health card for Beginner View."""

    model_config = ConfigDict(frozen=True)

    key: str
    title: str
    value_display: str
    status: Literal["healthy", "watch", "caution", "neutral"]
    explanation: str


class IntelligenceCard(BaseModel):
    """UI-ready intelligence item with explicit CredibilityBadge."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    title: str
    url: str | None = None
    published_at: datetime
    category: str
    credibility_tier: CredibilityTier
    credibility_badge: CredibilityBadge
    related_symbols: list[str] = Field(default_factory=list)
    snippet: str = ""


class BeginnerMarketView(BaseModel):
    """Default UIMode.BEGINNER response contract."""

    model_config = ConfigDict(frozen=True)

    mode: Literal["beginner"] = UIMode.BEGINNER.value
    symbol: str
    asset_class: AssetClass | None = None
    latest_price: float | None = None
    price_change_pct: float | None = None
    plain_summary: str
    health_cards: list[HealthCard] = Field(default_factory=list)
    intelligence_feed: list[IntelligenceCard] = Field(default_factory=list)
    data_timestamp_utc: str


class ProMarketView(BaseModel):
    """Secondary UIMode.PRO response contract with raw OHLCV, indicators, and quant export."""

    model_config = ConfigDict(frozen=True)

    mode: Literal["pro"] = UIMode.PRO.value
    symbol: str
    # REQ-FH-033: lets the chart pick its default duration (1Y for INDEX/FUTURE, 3M otherwise).
    asset_class: AssetClass | None = None
    latest_price: float | None = None
    bars: list[dict[str, Any]] = Field(default_factory=list)
    indicators: dict[str, Any] = Field(default_factory=dict)
    fundamental: dict[str, Any] | None = None
    intelligence_feed: list[IntelligenceCard] = Field(default_factory=list)
    quant_export_endpoint: str
    data_timestamp_utc: str


def to_intelligence_card(item: IntelligenceItem) -> IntelligenceCard:
    snippet = item.raw_text.strip()[:220]
    return IntelligenceCard(
        source_id=item.source_id,
        title=item.title,
        url=item.url,
        published_at=item.published_at,
        category=item.category,
        credibility_tier=item.credibility_tier,
        credibility_badge=badge_for_tier(item.credibility_tier),
        related_symbols=list(item.related_symbols),
        snippet=snippet,
    )


def _last_non_none(series: Sequence[float | None]) -> float | None:
    for val in reversed(series):
        if val is not None:
            return val
    return None


def build_market_view(
    symbol: str,
    bars: Sequence[OHLCVBar],
    intelligence: Sequence[IntelligenceItem],
    *,
    mode: UIMode = UIMode.BEGINNER,
    fundamental: FundamentalSnapshot | None = None,
    asset_class: AssetClass | None = None,
) -> BeginnerMarketView | ProMarketView:
    """Build either the Beginner View (default) or Pro View contract for a CanonicalSymbol."""
    canonical = str(CanonicalSymbol.normalize(symbol))
    ordered_bars = sorted(bars, key=lambda b: b.bar_timestamp)
    closes = extract_adjusted_closes(ordered_bars)

    latest_price = closes[-1] if closes else None
    price_change_pct: float | None = None
    if len(closes) >= 2 and closes[-2] > 0:
        price_change_pct = round(((closes[-1] - closes[-2]) / closes[-2]) * 100.0, 2)

    sma20 = compute_sma(closes, 20) if closes else []
    sma50 = compute_sma(closes, 50) if closes else []
    rsi14 = compute_rsi(closes, 14) if closes else []
    macd = compute_macd(closes) if closes else {"macd": [], "signal": [], "histogram": []}
    volatility = compute_annualized_volatility(closes) if len(closes) >= 2 else None
    max_dd = compute_max_drawdown(closes) if closes else None

    cards = [to_intelligence_card(item) for item in intelligence]
    ts_utc = (
        ordered_bars[-1].bar_timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        if ordered_bars
        else datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )

    if mode == UIMode.PRO:
        return ProMarketView(
            symbol=canonical,
            asset_class=asset_class,
            latest_price=latest_price,
            bars=[b.model_dump(mode="json") for b in ordered_bars],
            indicators={
                "sma20": sma20,
                "sma50": sma50,
                "rsi14": rsi14,
                "macd": macd,
                "annualized_volatility": volatility,
                "max_drawdown": max_dd,
            },
            fundamental=fundamental.model_dump(mode="json") if fundamental is not None else None,
            intelligence_feed=cards,
            quant_export_endpoint=f"/api/v1/quant/export?symbol={canonical}&as_of_ts={ts_utc}",
            data_timestamp_utc=ts_utc,
        )

    # UIMode.BEGINNER (default)
    health_cards: list[HealthCard] = []

    latest_sma20 = _last_non_none(sma20)
    if latest_price is not None and latest_sma20 is not None:
        above = latest_price >= latest_sma20
        health_cards.append(
            HealthCard(
                key="trend",
                title="Price Trend",
                value_display="Above 20-day average" if above else "Below 20-day average",
                status="healthy" if above else "watch",
                explanation=(
                    f"Latest price ({latest_price:.2f}) is trading "
                    f"{'above' if above else 'below'} its 20-day average ({latest_sma20:.2f})."
                ),
            )
        )
    else:
        health_cards.append(
            HealthCard(
                key="trend",
                title="Price Trend",
                value_display="Insufficient history",
                status="neutral",
                explanation="At least 20 daily bars are needed to measure the short-term price trend.",
            )
        )

    market_level = asset_class in LONG_HISTORY_ASSET_CLASSES

    latest_rsi = _last_non_none(rsi14)
    if latest_rsi is not None and not market_level:
        if latest_rsi >= 70:
            rsi_status: Literal["healthy", "watch", "caution", "neutral"] = "caution"
            rsi_note = "Momentum is elevated (overbought zone above 70); short-term pullbacks are more common."
        elif latest_rsi <= 30:
            rsi_status = "watch"
            rsi_note = "Momentum is stretched to the downside (oversold zone below 30)."
        else:
            rsi_status = "healthy"
            rsi_note = "Momentum sits in a balanced mid-range (30–70)."
        health_cards.append(
            HealthCard(
                key="momentum",
                title="Momentum (RSI-14)",
                value_display=f"{latest_rsi:.1f}",
                status=rsi_status,
                explanation=rsi_note,
            )
        )

    if volatility is not None:
        vol_pct = volatility * 100.0
        vol_status: Literal["healthy", "watch", "caution", "neutral"] = (
            "caution" if vol_pct >= 40.0 else ("watch" if vol_pct >= 25.0 else "healthy")
        )
        health_cards.append(
            HealthCard(
                key="risk",
                title="Price Volatility",
                value_display=f"{vol_pct:.1f}% annualized",
                status=vol_status,
                explanation=(
                    "Measures how sharply the price swings over a year; "
                    f"max historical drop in this window was {(abs(max_dd or 0.0) * 100.0):.1f}%."
                ),
            )
        )

    if market_level:
        health_cards.append(_fifty_two_week_card(closes))
    if asset_class == AssetClass.FUTURE:
        as_of = ordered_bars[-1].bar_timestamp.date() if ordered_bars else datetime.now(timezone.utc).date()
        health_cards.append(_contract_card(CanonicalSymbol(canonical).code, as_of))

    if fundamental is not None and fundamental.pe_ratio is not None and not market_level:
        pe = fundamental.pe_ratio
        pe_status: Literal["healthy", "watch", "caution", "neutral"] = (
            "caution" if pe > 40 or pe < 0 else ("watch" if pe > 25 else "healthy")
        )
        health_cards.append(
            HealthCard(
                key="valuation",
                title="Valuation (P/E Ratio)",
                value_display=f"{pe:.1f}x",
                status=pe_status,
                explanation="Compares share price to annual earnings per share from official filings.",
            )
        )

    if latest_price is not None:
        change_text = (
            f" ({price_change_pct:+.2f}% vs prior close)" if price_change_pct is not None else ""
        )
        # REQ-FH-028: no "Showing N cards and M news items" sentence; the page shows both already.
        plain_summary = f"{canonical} last closed at {latest_price:.2f}{change_text}."
    else:
        plain_summary = f"No cached price history yet for {canonical}."

    return BeginnerMarketView(
        symbol=canonical,
        asset_class=asset_class,
        latest_price=latest_price,
        price_change_pct=price_change_pct,
        plain_summary=plain_summary,
        health_cards=health_cards,
        intelligence_feed=cards,
        data_timestamp_utc=ts_utc,
    )


def _fifty_two_week_card(closes: Sequence[float]) -> HealthCard:
    """REQ-FH-027: distance of the latest close below the highest close of the last 252 bars."""
    if len(closes) < FIFTY_TWO_WEEK_BARS:
        return HealthCard(
            key="high_52w",
            title="Distance from 52-Week High",
            value_display="Insufficient history",
            status="neutral",
            explanation=f"At least {FIFTY_TWO_WEEK_BARS} daily bars (about one year) are needed; {len(closes)} available.",
        )
    window = closes[-FIFTY_TWO_WEEK_BARS:]
    high = max(window)
    latest = closes[-1]
    below_pct = (high - latest) / high * 100.0 if high > 0 else 0.0
    status: Literal["healthy", "watch", "caution", "neutral"] = (
        "healthy" if below_pct <= 10.0 else ("watch" if below_pct <= 20.0 else "caution")
    )
    display = "At 52-week high" if below_pct < 0.005 else f"{below_pct:.1f}% below 52-week high"
    return HealthCard(
        key="high_52w",
        title="Distance from 52-Week High",
        value_display=display,
        status=status,
        explanation=(
            f"The highest close of the last {FIFTY_TWO_WEEK_BARS} trading days was {high:.2f}; "
            "a drop of more than 20% from a peak is commonly called a bear market."
        ),
    )


def _contract_card(root: str, as_of: date) -> HealthCard:
    """REQ-FH-027: front quarterly contract and its Roll Date from the CME calendar."""
    front = front_quarterly_contract(root, as_of)
    return HealthCard(
        key="contract",
        title="Futures Contract",
        value_display=f"{front.code}, rolls {front.roll_date.isoformat()}",
        status="neutral",
        explanation=(
            f"This is a main continuous series. The front contract is {front.code} "
            f"(expires {front.expiry.isoformat()}); trading usually moves to the next quarterly "
            f"contract on the Roll Date, 8 days before expiry. Prices can jump at a roll."
        ),
    )
