"""One-shot Instrument Catalog sync (REQ-FH-020): `python -m backend.worker.catalog_sync`.

The resident worker also re-syncs each listing exchange once its catalog is older than 24 hours.
"""

from __future__ import annotations

import asyncio
import logging

from backend.core.config import Settings
from backend.providers.catalog.sources import EODHDExchangeCatalogSource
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
    try:
        catalog = InstrumentCatalog(db)
        report = await catalog.sync(EODHDExchangeCatalogSource(settings.eodhd_api_key))
        logger.info(
            "Catalog %s synced: total=%d inserted=%d updated=%d deactivated=%d",
            report.listing_exchange,
            report.total,
            report.inserted,
            report.updated,
            report.deactivated,
        )
        return 0
    except Exception as exc:
        logger.error("Catalog sync failed: %s", sanitize_exception(exc))
        return 1
    finally:
        await db.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
