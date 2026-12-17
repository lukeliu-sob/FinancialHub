"""Server-persisted Watchlist (REQ-FH-022)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select

from backend.core.models import CanonicalSymbol
from backend.storage.database import DatabaseManager, WatchlistEntryORM

WATCHLIST_MAX_ENTRIES = 200


class WatchlistFullError(RuntimeError):
    """Raised when adding a new entry would exceed WATCHLIST_MAX_ENTRIES."""


@dataclass(frozen=True)
class WatchlistEntry:
    symbol: str
    added_at: datetime


class WatchlistStore:
    def __init__(self, db: DatabaseManager, *, max_entries: int = WATCHLIST_MAX_ENTRIES) -> None:
        self.db = db
        self.max_entries = max_entries

    async def list_entries(self) -> list[WatchlistEntry]:
        async with self.db.session_factory() as session:
            rows = (
                await session.execute(
                    select(WatchlistEntryORM).order_by(WatchlistEntryORM.added_at.asc(), WatchlistEntryORM.symbol.asc())
                )
            ).scalars().all()
        return [
            WatchlistEntry(
                symbol=row.symbol,
                added_at=row.added_at if row.added_at.tzinfo else row.added_at.replace(tzinfo=timezone.utc),
            )
            for row in rows
        ]

    async def symbols(self) -> list[str]:
        return [entry.symbol for entry in await self.list_entries()]

    async def add(self, symbol: str) -> bool:
        """Idempotent add; returns True when a new entry was created."""
        canonical = str(CanonicalSymbol.normalize(symbol))
        async with self.db.session_factory() as session:
            async with session.begin():
                if await session.get(WatchlistEntryORM, canonical) is not None:
                    return False
                count = (await session.execute(select(func.count()).select_from(WatchlistEntryORM))).scalar_one()
                if count >= self.max_entries:
                    raise WatchlistFullError(f"Watchlist is limited to {self.max_entries} entries.")
                session.add(WatchlistEntryORM(symbol=canonical, added_at=datetime.now(timezone.utc)))
        return True

    async def remove(self, symbol: str) -> bool:
        canonical = str(CanonicalSymbol.normalize(symbol))
        async with self.db.session_factory() as session:
            async with session.begin():
                row = await session.get(WatchlistEntryORM, canonical)
                if row is None:
                    return False
                await session.delete(row)
        return True
