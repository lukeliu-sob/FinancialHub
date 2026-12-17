"""Instrument Catalog sources keyed by listing exchange (REQ-FH-020).

Each source returns every instrument listed on one exchange. NASDAQ is served from the
EODHD exchange symbol list for US; further exchanges (starting with HKEX) plug in as new
EODHDExchangeCatalogSource configurations or new BaseCatalogSource subclasses.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any

import httpx

from backend.core.models import AssetClass, InstrumentRecord
from backend.providers.base import ProviderUnavailableError

logger = logging.getLogger(__name__)

# EODHD "Type" values observed in the US exchange symbol list (verified 2026-12-17).
EODHD_TYPE_TO_ASSET_CLASS: dict[str, AssetClass] = {
    "common stock": AssetClass.EQUITY,
    "preferred stock": AssetClass.EQUITY,
    "etf": AssetClass.ETF,
    "fund": AssetClass.FUND,
    "mutual fund": AssetClass.FUND,
    "index": AssetClass.INDEX,
}


def map_eodhd_type(raw_type: str | None) -> AssetClass:
    if not raw_type:
        return AssetClass.OTHER
    return EODHD_TYPE_TO_ASSET_CLASS.get(raw_type.strip().lower(), AssetClass.OTHER)


class BaseCatalogSource(ABC):
    """Returns every instrument listed on one listing exchange."""

    source_id: str = "base_catalog"
    listing_exchange: str = ""

    @abstractmethod
    async def fetch_instruments(self) -> list[InstrumentRecord]:
        raise NotImplementedError


class EODHDExchangeCatalogSource(BaseCatalogSource):
    """Catalog source backed by the EODHD exchange symbol list.

    listing_exchange: our label for the exchange (e.g. NASDAQ, HKEX).
    eodhd_exchange_code: the list to download (e.g. US, HK).
    exchange_filter: keep rows whose "Exchange" field equals this value (None keeps all rows).
    symbol_suffix: Canonical Symbol suffix for the rows (e.g. US, HK).
    """

    source_id = "eodhd_exchange_symbols"
    base_url = "https://eodhd.com/api"

    def __init__(
        self,
        api_key: str,
        *,
        listing_exchange: str = "NASDAQ",
        eodhd_exchange_code: str = "US",
        exchange_filter: str | None = "NASDAQ",
        symbol_suffix: str = "US",
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 60.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.listing_exchange = listing_exchange
        self.eodhd_exchange_code = eodhd_exchange_code
        self.exchange_filter = exchange_filter
        self.symbol_suffix = symbol_suffix
        self._client = client
        self.timeout_seconds = timeout_seconds

    async def _download(self) -> Any:
        if not self.api_key:
            raise ProviderUnavailableError("EODHD_API_KEY is not configured.")
        url = f"{self.base_url}/exchange-symbol-list/{self.eodhd_exchange_code}"
        params = {"api_token": self.api_key, "fmt": "json"}
        if self._client is not None:
            resp = await self._client.get(url, params=params)
            resp.raise_for_status()
            return resp.json()
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            return resp.json()

    async def fetch_instruments(self) -> list[InstrumentRecord]:
        payload = await self._download()
        if not isinstance(payload, list):
            raise ProviderUnavailableError("EODHD exchange symbol list returned an unexpected payload.")

        records: list[InstrumentRecord] = []
        skipped = 0
        for row in payload:
            if not isinstance(row, dict):
                skipped += 1
                continue
            if self.exchange_filter is not None and row.get("Exchange") != self.exchange_filter:
                continue
            code = str(row.get("Code") or "").strip()
            name = str(row.get("Name") or "").strip() or code
            try:
                records.append(
                    InstrumentRecord(
                        symbol=f"{code}.{self.symbol_suffix}",
                        asset_class=map_eodhd_type(row.get("Type")),
                        listing_exchange=self.listing_exchange,
                        name_en=name[:256],
                        currency=(str(row.get("Currency")).strip() or None) if row.get("Currency") else None,
                        instrument_type=(str(row.get("Type")).strip()[:64] or None) if row.get("Type") else None,
                    )
                )
            except ValueError:
                skipped += 1
        if skipped:
            logger.info("Catalog source %s skipped %d malformed rows", self.listing_exchange, skipped)
        return records
