"""One-shot Instrument Catalog sync for NASDAQ, HKEX, SSE, SZSE, INDX and CME continuous futures
(REQ-FH-020, REQ-FH-025, REQ-FH-026).

Run with `python -m backend.worker.catalog_sync`.

The resident worker also re-syncs each listing exchange once its catalog is older than 24 hours.
"""

from __future__ import annotations

import asyncio
import logging

from backend.core.config import Settings
from backend.providers.catalog.sources import default_catalog_sources
from backend.storage.database import DatabaseManager
from backend.storage.instrument_catalog import InstrumentCatalog
from backend.worker.scheduler import sanitize_exception

logger = logging.getLogger(__name__)


async def _main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # REQ-FH-012: httpx logs full request URLs at INFO, which include api_token query parameters.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    settings = Settings.from_env()
    db = DatabaseManager(settings.database_url)
    await db.init_db()
    failures = 0
    if not settings.eodhd_api_key:
        # Only the static CME list can sync without a key; report the missing EODHD sources as a failure.
        failures += 1
        logger.error("EODHD_API_KEY is not configured; EODHD catalog sources are skipped.")
    try:
        catalog = InstrumentCatalog(db)
        for source in default_catalog_sources(settings.eodhd_api_key):
            try:
                report = await catalog.sync(source)
            except Exception as exc:
                failures += 1
                logger.error("Catalog sync failed for %s: %s", source.listing_exchange, sanitize_exception(exc))
                continue
            logger.info(
                "Catalog %s synced: total=%d inserted=%d updated=%d deactivated=%d",
                report.listing_exchange,
                report.total,
                report.inserted,
                report.updated,
                report.deactivated,
            )
        return 1 if failures else 0
    finally:
        await db.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
