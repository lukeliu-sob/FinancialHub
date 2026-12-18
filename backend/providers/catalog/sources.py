"""Instrument Catalog sources keyed by listing exchange (REQ-FH-020, REQ-FH-025, REQ-FH-026).

Each source returns every instrument listed on one exchange. NASDAQ is served from the
EODHD exchange symbol list for US; further exchanges (starting with HKEX) plug in as new
EODHDExchangeCatalogSource configurations or new BaseCatalogSource subclasses. Indices come
from the EODHD INDX list (REQ-FH-025); main continuous futures come from a static list in
code because neither provider offers a futures symbol list (REQ-FH-026).
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, Callable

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


def normalize_hk_code(code: str) -> str | None:
    """HKEX codes: numeric codes become 4+ digits without extra zeros (700, 0700, 00700 -> 0700).

    EODHD lists legacy rows with an "-OL" suffix (for example 0020-OL, Wheelock, privatized
    in 2020); they are skipped. Non-numeric codes such as fund identifiers are kept as is.
    """
    cleaned = code.strip().upper()
    if cleaned.endswith("-OL"):
        return None
    if cleaned.isdigit():
        return str(int(cleaned)).zfill(4)
    return cleaned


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
    code_normalizer: maps a raw code to the canonical code, or None to skip the row. When two
        rows map to the same code, the row whose raw code already equals it wins.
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
        code_normalizer: Callable[[str], str | None] | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.listing_exchange = listing_exchange
        self.eodhd_exchange_code = eodhd_exchange_code
        self.exchange_filter = exchange_filter
        self.symbol_suffix = symbol_suffix
        self._client = client
        self.timeout_seconds = timeout_seconds
        self.code_normalizer = code_normalizer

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

        records: dict[str, tuple[bool, InstrumentRecord]] = {}
        skipped = 0
        for row in payload:
            if not isinstance(row, dict):
                skipped += 1
                continue
            if self.exchange_filter is not None and row.get("Exchange") != self.exchange_filter:
                continue
            raw_code = str(row.get("Code") or "").strip()
            code = self.code_normalizer(raw_code) if self.code_normalizer else raw_code
            if not code:
                skipped += 1
                continue
            name = str(row.get("Name") or "").strip() or code
            try:
                rec = InstrumentRecord(
                    symbol=f"{code}.{self.symbol_suffix}",
                    asset_class=map_eodhd_type(row.get("Type")),
                    listing_exchange=self.listing_exchange,
                    name_en=name[:256],
                    currency=(str(row.get("Currency")).strip() or None) if row.get("Currency") else None,
                    instrument_type=(str(row.get("Type")).strip()[:64] or None) if row.get("Type") else None,
                )
            except ValueError:
                skipped += 1
                continue
            exact = raw_code.upper() == code
            previous = records.get(rec.symbol)
            if previous is None or (exact and not previous[0]):
                records[rec.symbol] = (exact, rec)
        if skipped:
            logger.info("Catalog source %s skipped %d malformed rows", self.listing_exchange, skipped)
        return [rec for _, rec in records.values()]


# Listing exchanges in the Instrument Catalog; search filters accept only these (REQ-FH-034).
LISTING_EXCHANGES: tuple[str, ...] = ("NASDAQ", "HKEX", "SSE", "SZSE", "INDX", "CME")

# Main continuous futures contracts (REQ-FH-026). Prices come from AKShare (Sina code per root).
CONTINUOUS_FUTURES: tuple[InstrumentRecord, ...] = (
    InstrumentRecord(
        symbol="NQ.CME",
        asset_class=AssetClass.FUTURE,
        listing_exchange="CME",
        name_en="Nasdaq-100 E-mini Futures (Main Continuous)",
        currency="USD",
        instrument_type="Continuous Future",
    ),
)


class StaticCatalogSource(BaseCatalogSource):
    """Catalog source backed by a fixed list of records defined in code."""

    source_id = "static_catalog"

    def __init__(self, listing_exchange: str, records: tuple[InstrumentRecord, ...] | list[InstrumentRecord]) -> None:
        self.listing_exchange = listing_exchange
        self._records = [r for r in records if r.listing_exchange == listing_exchange]

    async def fetch_instruments(self) -> list[InstrumentRecord]:
        return list(self._records)


def continuous_futures_source() -> StaticCatalogSource:
    return StaticCatalogSource("CME", CONTINUOUS_FUTURES)


def default_catalog_sources(api_key: str) -> list[BaseCatalogSource]:
    """Catalog sources: NASDAQ, HKEX, SSE, SZSE and INDX from EODHD (only with an API key),
    plus the static CME continuous futures list (REQ-FH-020, REQ-FH-025, REQ-FH-026)."""
    sources: list[BaseCatalogSource] = []
    if api_key.strip():
        sources.extend(_eodhd_catalog_sources(api_key))
    sources.append(continuous_futures_source())
    return sources


def _eodhd_catalog_sources(api_key: str) -> list[BaseCatalogSource]:
    return [
        EODHDExchangeCatalogSource(api_key),
        EODHDExchangeCatalogSource(
            api_key,
            listing_exchange="HKEX",
            eodhd_exchange_code="HK",
            exchange_filter="HK",
            symbol_suffix="HK",
            code_normalizer=normalize_hk_code,
        ),
        EODHDExchangeCatalogSource(
            api_key,
            listing_exchange="SSE",
            eodhd_exchange_code="SHG",
            exchange_filter="SHG",
            symbol_suffix="SHG",
        ),
        EODHDExchangeCatalogSource(
            api_key,
            listing_exchange="SZSE",
            eodhd_exchange_code="SHE",
            exchange_filter="SHE",
            symbol_suffix="SHE",
        ),
        EODHDExchangeCatalogSource(
            api_key,
            listing_exchange="INDX",
            eodhd_exchange_code="INDX",
            exchange_filter="INDX",
            symbol_suffix="INDX",
        ),
    ]
