"""Canonical domain models and glossary types for FinancialHub.

All terms align with spec/glossary.md:
- CanonicalSymbol
- OHLCVBar (with adjusted_close and UTC bar_timestamp)
- FundamentalSnapshot (with UTC filed_at for zero look-ahead bias)
- MacroPoint
- CredibilityTier (T1_OFFICIAL, T2_MEDIA, T3_SOCIAL)
- IntelligenceItem (with UTC published_at, UTC ingested_at, and content_hash)
- AssetClass and InstrumentRecord (Instrument Catalog entries, REQ-FH-020)
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9\-]{0,14}\.[A-Z]{2,6}$")


def ensure_utc(dt: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC. Rejects naive datetimes."""
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError("Timestamp must be timezone-aware (UTC required).")
    return dt.astimezone(timezone.utc)


def compute_content_hash(source_id: str, url: str | None, title: str, raw_text: str) -> str:
    """Compute deterministic SHA-256 deduplication hash for an IntelligenceItem."""
    canonical = (url or "").strip().lower()
    if canonical:
        payload = f"{source_id.strip().lower()}|url|{canonical}"
    else:
        norm_title = " ".join(title.strip().lower().split())
        norm_body = " ".join(raw_text.strip().lower().split())[:512]
        payload = f"{source_id.strip().lower()}|text|{norm_title}|{norm_body}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class CanonicalSymbol(str):
    """Exchange-qualified canonical instrument symbol (e.g., AAPL.US, 0700.HK, 600519.SHG)."""

    @classmethod
    def normalize(cls, raw: str) -> "CanonicalSymbol":
        cleaned = raw.strip().upper()
        if not SYMBOL_PATTERN.match(cleaned):
            raise ValueError(
                f"Invalid CanonicalSymbol '{raw}'. Expected '<CODE>.<EXCHANGE>' (e.g., AAPL.US, 0700.HK, 600519.SHG)."
            )
        return cls(cleaned)

    @property
    def code(self) -> str:
        return self.split(".", 1)[0]

    @property
    def exchange(self) -> str:
        return self.split(".", 1)[1]


class CredibilityTier(str, Enum):
    """Deterministic trust rank assigned to intelligence sources."""

    T1_OFFICIAL = "T1_OFFICIAL"
    T2_MEDIA = "T2_MEDIA"
    T3_SOCIAL = "T3_SOCIAL"


class AssetClass(str, Enum):
    """Kind of listed instrument stored in the Instrument Catalog (REQ-FH-020)."""

    EQUITY = "EQUITY"
    ETF = "ETF"
    FUND = "FUND"
    INDEX = "INDEX"
    COMMODITY = "COMMODITY"
    FUTURE = "FUTURE"
    FX = "FX"
    OTHER = "OTHER"


class InstrumentRecord(BaseModel):
    """One Instrument Catalog entry (REQ-FH-020)."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    asset_class: AssetClass
    listing_exchange: str = Field(min_length=1, max_length=32)
    name_en: str = Field(min_length=1, max_length=256)
    currency: str | None = Field(default=None, max_length=16)
    instrument_type: str | None = Field(default=None, max_length=64)
    active: bool = True
    last_synced_at: datetime | None = None

    @field_validator("symbol")
    @classmethod
    def _validate_symbol(cls, v: str) -> str:
        return str(CanonicalSymbol.normalize(v))

    @field_validator("last_synced_at")
    @classmethod
    def _validate_utc(cls, v: datetime | None) -> datetime | None:
        return ensure_utc(v) if v is not None else None

    @property
    def code(self) -> str:
        return self.symbol.split(".", 1)[0]


class OHLCVBar(BaseModel):
    """One price-volume record for a CanonicalSymbol."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    bar_timestamp: datetime
    open: float = Field(ge=0.0)
    high: float = Field(ge=0.0)
    low: float = Field(ge=0.0)
    close: float = Field(ge=0.0)
    adjusted_close: float = Field(ge=0.0)
    volume: int = Field(ge=0)
    source: str = "eodhd"

    @field_validator("symbol")
    @classmethod
    def _validate_symbol(cls, v: str) -> str:
        return str(CanonicalSymbol.normalize(v))

    @field_validator("bar_timestamp")
    @classmethod
    def _validate_utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @model_validator(mode="after")
    def _validate_ohlc_bounds(self) -> "OHLCVBar":
        if self.high < self.low:
            raise ValueError(f"OHLCVBar high ({self.high}) cannot be less than low ({self.low}).")
        return self


class QuoteSnapshot(BaseModel):
    """Latest real-time or delayed quote snapshot."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    quote_timestamp: datetime
    price: float = Field(ge=0.0)
    open: float | None = None
    high: float | None = None
    low: float | None = None
    previous_close: float | None = None
    change: float | None = None
    change_percent: float | None = None
    volume: int | None = None
    source: str = "eodhd"

    @field_validator("symbol")
    @classmethod
    def _validate_symbol(cls, v: str) -> str:
        return str(CanonicalSymbol.normalize(v))

    @field_validator("quote_timestamp")
    @classmethod
    def _validate_utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)


class CorporateAction(BaseModel):
    """Dividend or stock split event."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    action_type: str  # "dividend" | "split"
    action_date: date
    value: float
    raw_value: str | None = None
    source: str = "eodhd"

    @field_validator("symbol")
    @classmethod
    def _validate_symbol(cls, v: str) -> str:
        return str(CanonicalSymbol.normalize(v))


class FundamentalSnapshot(BaseModel):
    """Point-in-time company fundamental record with mandatory UTC filed_at."""

    model_config = ConfigDict(frozen=True)

    symbol: str
    filed_at: datetime
    period_end: date | None = None
    name: str | None = None
    pe_ratio: float | None = None
    pb_ratio: float | None = None
    market_cap: float | None = None
    revenue: float | None = None
    net_income: float | None = None
    currency: str | None = None
    source: str
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("symbol")
    @classmethod
    def _validate_symbol(cls, v: str) -> str:
        return str(CanonicalSymbol.normalize(v))

    @field_validator("filed_at")
    @classmethod
    def _validate_utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)


class MacroPoint(BaseModel):
    """Macroeconomic time-series observation with UTC published_at."""

    model_config = ConfigDict(frozen=True)

    series_id: str
    country: str
    observation_date: date
    published_at: datetime
    value: float
    unit: str | None = None
    source: str

    @field_validator("published_at")
    @classmethod
    def _validate_utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)


class IntelligenceItem(BaseModel):
    """Normalized record of news, RSS, crawled announcement, or social post."""

    model_config = ConfigDict(frozen=True)

    source_id: str = Field(min_length=1)
    source_type: str = Field(min_length=1)  # official_rss | news_api | rss | crawler | social
    credibility_tier: CredibilityTier
    title: str = Field(min_length=1)
    url: str | None = None
    raw_text: str = ""
    published_at: datetime
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    content_hash: str = ""
    related_symbols: list[str] = Field(default_factory=list)
    category: str = "general"  # ticker | macro | politics | social | general
    sentiment_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    # REQ-FH-040: article page text fetched after ingestion; never part of content_hash.
    full_text: str | None = None

    @field_validator("url")
    @classmethod
    def _validate_safe_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("IntelligenceItem.url must be a valid http:// or https:// URL.")
        return cleaned

    @field_validator("published_at", "ingested_at")
    @classmethod
    def _validate_utc(cls, v: datetime) -> datetime:
        return ensure_utc(v)

    @field_validator("related_symbols")
    @classmethod
    def _validate_symbols(cls, v: list[str]) -> list[str]:
        return [str(CanonicalSymbol.normalize(s)) for s in v]

    @model_validator(mode="after")
    def _populate_content_hash(self) -> "IntelligenceItem":
        if not self.content_hash:
            digest = compute_content_hash(self.source_id, self.url, self.title, self.raw_text)
            object.__setattr__(self, "content_hash", digest)
        return self
