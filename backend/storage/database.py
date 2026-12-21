"""Dialect-neutral async SQLAlchemy 2.0 database layer (SQLite dev / PostgreSQL cloud).

Uses a custom UTCDateTime TypeDecorator so SQLite and PostgreSQL both normalize
timezone-aware timestamps to UTC on write and restore timezone.utc on read,
preventing SQLite wall-clock offset stripping bugs.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    Index,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    event,
)
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from backend.core.models import ensure_utc


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores timezone-aware datetimes normalized to UTC across SQLite and PostgreSQL."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        utc_val = ensure_utc(value)
        if dialect.name == "sqlite":
            # Store normalized UTC naive datetime so SQLite lexicographic comparisons are exact UTC
            return utc_val.replace(tzinfo=None)
        return utc_val

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    pass


class OHLCVBarORM(Base):
    __tablename__ = "ohlcv_bars"
    __table_args__ = (
        UniqueConstraint("symbol", "bar_timestamp", name="uq_ohlcv_symbol_ts"),
        Index("ix_ohlcv_symbol_ts", "symbol", "bar_timestamp"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    bar_timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    adjusted_close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="eodhd")
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)


class MarketFetchCoverageORM(Base):
    """Tracks fetched [start_date, end_date] ranges per symbol to prevent partial cache poisoning."""

    __tablename__ = "market_fetch_coverage"
    __table_args__ = (Index("ix_coverage_symbol_dates", "symbol", "start_date", "end_date"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)


class FundamentalSnapshotORM(Base):
    __tablename__ = "fundamental_snapshots"
    __table_args__ = (
        UniqueConstraint("symbol", "source", "filed_at", name="uq_fundamental_symbol_source_filed"),
        Index("ix_fundamental_symbol_filed", "symbol", "filed_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    filed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    pe_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    pb_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    revenue: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_income: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    extra_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class IntelligenceItemORM(Base):
    __tablename__ = "intelligence_items"
    __table_args__ = (
        UniqueConstraint("content_hash", name="uq_intelligence_content_hash"),
        Index("ix_intelligence_published_at", "published_at"),
        Index("ix_intelligence_tier_published", "credibility_tier", "published_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    credibility_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    published_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    related_symbols_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="general")
    sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)


class ArticleTextStatus(str, Enum):
    """Outcome of one article page fetch (REQ-FH-040)."""

    OK = "ok"
    EMPTY_OR_PAYWALLED = "empty_or_paywalled"
    BLOCKED_BY_ROBOTS = "blocked_by_robots"
    FAILED = "failed"


class IntelligenceArticleTextORM(Base):
    """Article page text fetched after ingestion (REQ-FH-040).

    Kept in its own table keyed by content_hash so the ingested row (raw_text, content_hash)
    never changes and existing databases gain the table through create_all without a migration.
    """

    __tablename__ = "intelligence_article_texts"

    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    full_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    full_text_status: Mapped[str] = mapped_column(String(32), nullable=False)
    full_text_fetched_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)


class InstrumentORM(Base):
    """Instrument Catalog entry (REQ-FH-020); rows are deactivated, never deleted, on delisting."""

    __tablename__ = "instruments"
    __table_args__ = (
        Index("ix_instruments_code", "code"),
        Index("ix_instruments_exchange_active", "listing_exchange", "active"),
    )

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(16), nullable=False)
    listing_exchange: Mapped[str] = mapped_column(String(32), nullable=False)
    name_en: Mapped[str] = mapped_column(String(256), nullable=False)
    currency: Mapped[str | None] = mapped_column(String(16), nullable=True)
    instrument_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_synced_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)


class WatchlistEntryORM(Base):
    """Server-persisted Watchlist entry (REQ-FH-022)."""

    __tablename__ = "watchlist"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    added_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)


class DatabaseManager:
    """Manages async SQLAlchemy engine and session factory for SQLite or PostgreSQL."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        if database_url.startswith("sqlite") and ":memory:" not in database_url:
            raw_path = database_url.split("///", 1)[-1]
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)

        self.engine: AsyncEngine = create_async_engine(database_url, echo=False, future=True)

        if database_url.startswith("sqlite"):
            @event.listens_for(self.engine.sync_engine, "connect")
            def _set_sqlite_pragmas(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA foreign_keys=ON;")
                cursor.close()

        self.session_factory = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False
        )

    async def init_db(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def close(self) -> None:
        await self.engine.dispose()
