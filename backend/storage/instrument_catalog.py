"""Instrument Catalog persistence, sync and search (REQ-FH-020, REQ-FH-034 superseding REQ-FH-021)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select

from backend.core.models import AssetClass, InstrumentRecord
from backend.providers.catalog.sources import BaseCatalogSource
from backend.storage.database import DatabaseManager, InstrumentORM

SEARCH_MAX_RESULTS = 20
SEARCH_MAX_QUERY_LENGTH = 32
SEARCH_MAX_OFFSET = 980  # REQ-FH-034: browsing stops at 1,000 matches


class CatalogSyncError(RuntimeError):
    """Raised when a sync would be unsafe (e.g. the source returned no instruments)."""


class InvalidSearchQuery(ValueError):
    """Raised for queries outside 1..32 printable ASCII characters (REQ-FH-034)."""


@dataclass(frozen=True)
class SearchPage:
    """One page of ranked search results plus the total number of filtered matches (REQ-FH-034)."""

    results: list[InstrumentRecord]
    total: int


@dataclass(frozen=True)
class CatalogSyncReport:
    listing_exchange: str
    total: int
    inserted: int
    updated: int
    deactivated: int


def validate_search_query(query: str) -> str:
    if not query or len(query) > SEARCH_MAX_QUERY_LENGTH:
        raise InvalidSearchQuery("Query must be 1 to 32 characters.")
    if any(not (32 <= ord(ch) < 127) for ch in query):
        raise InvalidSearchQuery("Query must contain printable ASCII characters only.")
    cleaned = query.strip()
    if not cleaned:
        raise InvalidSearchQuery("Query must not be blank.")
    return cleaned


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_rank(record_code: str, record_symbol: str, record_name: str, query: str) -> int | None:
    """0 exact code/symbol, 1 code prefix, 2 name word-prefix, 3 name substring, None no match."""
    q_upper = query.upper()
    if record_code == q_upper or record_symbol == q_upper:
        return 0
    if record_code.startswith(q_upper):
        return 1
    name = record_name.lower()
    q_lower = query.lower()
    idx = name.find(q_lower)
    if idx == -1:
        return None
    while idx != -1:
        if idx == 0 or not name[idx - 1].isalnum():
            return 2
        idx = name.find(q_lower, idx + 1)
    return 3


def _to_record(row: InstrumentORM) -> InstrumentRecord:
    return InstrumentRecord(
        symbol=row.symbol,
        asset_class=AssetClass(row.asset_class),
        listing_exchange=row.listing_exchange,
        name_en=row.name_en,
        currency=row.currency,
        instrument_type=row.instrument_type,
        active=row.active,
        last_synced_at=row.last_synced_at,
    )


class InstrumentCatalog:
    """Local catalog of listed instruments used for search and Watchlist validation."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def sync(self, source: BaseCatalogSource) -> CatalogSyncReport:
        records = await source.fetch_instruments()
        if not records:
            raise CatalogSyncError(
                f"Catalog source for {source.listing_exchange} returned no instruments; keeping existing rows."
            )
        now = datetime.now(timezone.utc)
        inserted = updated = deactivated = 0
        unique: dict[str, InstrumentRecord] = {}
        for rec in records:
            unique.setdefault(rec.symbol, rec)

        async with self.db.session_factory() as session:
            async with session.begin():
                existing_rows = (
                    await session.execute(
                        select(InstrumentORM).where(InstrumentORM.listing_exchange == source.listing_exchange)
                    )
                ).scalars().all()
                existing = {row.symbol: row for row in existing_rows}

                for symbol, rec in unique.items():
                    row = existing.get(symbol)
                    if row is None:
                        row = await session.get(InstrumentORM, symbol)
                    if row is None:
                        session.add(
                            InstrumentORM(
                                symbol=symbol,
                                code=rec.code,
                                asset_class=rec.asset_class.value,
                                listing_exchange=rec.listing_exchange,
                                name_en=rec.name_en,
                                currency=rec.currency,
                                instrument_type=rec.instrument_type,
                                active=True,
                                last_synced_at=now,
                            )
                        )
                        inserted += 1
                    else:
                        row.code = rec.code
                        row.asset_class = rec.asset_class.value
                        row.listing_exchange = rec.listing_exchange
                        row.name_en = rec.name_en
                        row.currency = rec.currency
                        row.instrument_type = rec.instrument_type
                        row.active = True
                        row.last_synced_at = now
                        updated += 1

                for symbol, row in existing.items():
                    if symbol not in unique and row.active:
                        row.active = False
                        row.last_synced_at = now
                        deactivated += 1

        return CatalogSyncReport(
            listing_exchange=source.listing_exchange,
            total=len(unique),
            inserted=inserted,
            updated=updated,
            deactivated=deactivated,
        )

    async def last_synced_at(self, listing_exchange: str) -> datetime | None:
        async with self.db.session_factory() as session:
            value = (
                await session.execute(
                    select(func.max(InstrumentORM.last_synced_at)).where(
                        InstrumentORM.listing_exchange == listing_exchange
                    )
                )
            ).scalar()
        if value is None:
            return None
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

    async def is_stale(self, listing_exchange: str, max_age: timedelta) -> bool:
        last = await self.last_synced_at(listing_exchange)
        return last is None or datetime.now(timezone.utc) - last >= max_age

    async def get(self, symbol: str) -> InstrumentRecord | None:
        async with self.db.session_factory() as session:
            row = await session.get(InstrumentORM, symbol.strip().upper())
        return _to_record(row) if row is not None else None

    async def get_active(self, symbol: str) -> InstrumentRecord | None:
        rec = await self.get(symbol)
        return rec if rec is not None and rec.active else None

    async def get_many(self, symbols: list[str]) -> dict[str, InstrumentRecord]:
        if not symbols:
            return {}
        async with self.db.session_factory() as session:
            rows = (
                await session.execute(select(InstrumentORM).where(InstrumentORM.symbol.in_(symbols)))
            ).scalars().all()
        return {row.symbol: _to_record(row) for row in rows}

    async def search(self, query: str, limit: int = SEARCH_MAX_RESULTS) -> list[InstrumentRecord]:
        """First page of ranked matches without filters (dropdown suggestions)."""
        return (await self.search_page(query, limit)).results

    async def search_page(
        self,
        query: str,
        limit: int = SEARCH_MAX_RESULTS,
        *,
        offset: int = 0,
        asset_class: AssetClass | None = None,
        listing_exchange: str | None = None,
    ) -> SearchPage:
        """REQ-FH-034: rank active catalog entries, filter, count and page; never calls a Market Provider."""
        cleaned = validate_search_query(query)
        limit = max(1, min(limit, SEARCH_MAX_RESULTS))
        offset = max(0, min(offset, SEARCH_MAX_OFFSET))
        upper_pat = _escape_like(cleaned.upper()) + "%"
        lower_pat = "%" + _escape_like(cleaned.lower()) + "%"
        conditions = [
            InstrumentORM.active.is_(True),
            or_(
                InstrumentORM.symbol == cleaned.upper(),
                InstrumentORM.code.like(upper_pat, escape="\\"),
                func.lower(InstrumentORM.name_en).like(lower_pat, escape="\\"),
            ),
        ]
        if asset_class is not None:
            conditions.append(InstrumentORM.asset_class == asset_class.value)
        if listing_exchange is not None:
            conditions.append(InstrumentORM.listing_exchange == listing_exchange)
        async with self.db.session_factory() as session:
            rows = (await session.execute(select(InstrumentORM).where(*conditions))).scalars().all()

        ranked: list[tuple[int, str, InstrumentORM]] = []
        for row in rows:
            rank = search_rank(row.code, row.symbol, row.name_en, cleaned)
            if rank is not None:
                ranked.append((rank, row.code, row))
        ranked.sort(key=lambda t: (t[0], t[1]))
        return SearchPage(
            results=[_to_record(row) for _, _, row in ranked[offset : offset + limit]],
            total=len(ranked),
        )
