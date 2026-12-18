"""Wave 1 Market, Fundamental, and Macro Providers + Registry (REQ-FH-008).

Combines:
- EODHD (US/HK/CN EOD OHLCV, real-time quote, splits/dividends)
- SEC EDGAR (US official XBRL fundamentals & filings)
- AKShare (CN/HK fundamentals, Chinese metadata, CN macro; main continuous futures OHLCV
  for '.CME' symbols, REQ-FH-026; optional dependency)
- FRED API & World Bank API (macro indicators)
- Local deterministic technical indicators (backend/core/indicators.py)
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from typing import Any, Callable

import httpx

from backend.core.indicators import (
    compute_annualized_volatility,
    compute_macd,
    compute_max_drawdown,
    compute_rsi,
    compute_sma,
    extract_adjusted_closes,
)
from backend.core.models import (
    CanonicalSymbol,
    CorporateAction,
    FundamentalSnapshot,
    MacroPoint,
    OHLCVBar,
    QuoteSnapshot,
)
from backend.providers.base import (
    BaseFundamentalProvider,
    BaseMacroProvider,
    BaseMarketProvider,
    CircuitBreaker,
    ProviderUnavailableError,
    RateLimiter,
)


def _parse_iso_date_utc(date_str: str) -> datetime:
    d = date.fromisoformat(date_str[:10])
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


class EODHDMarketProvider(BaseMarketProvider):
    """Primary cross-market OHLCV, quote, and corporate-actions provider."""

    provider_id = "eodhd"
    base_url = "https://eodhd.com/api"

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.AsyncClient | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self._client = client
        self.rate_limiter = rate_limiter or RateLimiter(min_interval_seconds=0.05)

    def _require_key(self) -> str:
        if not self.api_key:
            raise ProviderUnavailableError("EODHD_API_KEY is not configured.")
        return self.api_key

    async def _get_json(self, path: str, params: dict[str, Any]) -> Any:
        key = self._require_key()
        await self.rate_limiter.acquire()
        merged = {**params, "api_token": key, "fmt": "json"}
        if self._client is not None:
            resp = await self._client.get(f"{self.base_url}{path}", params=merged)
            resp.raise_for_status()
            return resp.json()
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{self.base_url}{path}", params=merged)
            resp.raise_for_status()
            return resp.json()

    async def fetch_ohlcv(
        self, symbol: str, start_date: date, end_date: date
    ) -> list[OHLCVBar]:
        canonical = str(CanonicalSymbol.normalize(symbol))
        payload = await self._get_json(
            f"/eod/{canonical}",
            {"from": start_date.isoformat(), "to": end_date.isoformat()},
        )
        if not isinstance(payload, list):
            return []
        bars: list[OHLCVBar] = []
        for row in payload:
            try:
                bars.append(
                    OHLCVBar(
                        symbol=canonical,
                        bar_timestamp=_parse_iso_date_utc(str(row["date"])),
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        adjusted_close=float(
                            row["close"] if row.get("adjusted_close") is None else row["adjusted_close"]
                        ),
                        volume=int(row.get("volume") or 0),
                        source=self.provider_id,
                    )
                )
            except (KeyError, ValueError, TypeError):
                continue
        return bars

    async def fetch_quote(self, symbol: str) -> QuoteSnapshot | None:
        canonical = str(CanonicalSymbol.normalize(symbol))
        row = await self._get_json(f"/real-time/{canonical}", {})
        if not isinstance(row, dict) or row.get("close") in (None, "NA"):
            return None
        ts_raw = row.get("timestamp")
        ts = (
            datetime.fromtimestamp(int(ts_raw), tz=timezone.utc)
            if isinstance(ts_raw, (int, float))
            else datetime.now(timezone.utc)
        )
        return QuoteSnapshot(
            symbol=canonical,
            quote_timestamp=ts,
            price=float(row["close"]),
            open=float(row["open"]) if row.get("open") not in (None, "NA") else None,
            high=float(row["high"]) if row.get("high") not in (None, "NA") else None,
            low=float(row["low"]) if row.get("low") not in (None, "NA") else None,
            previous_close=(
                float(row["previousClose"]) if row.get("previousClose") not in (None, "NA") else None
            ),
            change=float(row["change"]) if row.get("change") not in (None, "NA") else None,
            change_percent=(
                float(row["change_p"]) if row.get("change_p") not in (None, "NA") else None
            ),
            volume=int(row["volume"]) if row.get("volume") not in (None, "NA") else None,
            source=self.provider_id,
        )

    async def fetch_corporate_actions(
        self, symbol: str, start_date: date
    ) -> list[CorporateAction]:
        canonical = str(CanonicalSymbol.normalize(symbol))
        actions: list[CorporateAction] = []

        divs = await self._get_json(f"/div/{canonical}", {"from": start_date.isoformat()})
        if isinstance(divs, list):
            for d in divs:
                if "date" in d and "value" in d:
                    actions.append(
                        CorporateAction(
                            symbol=canonical,
                            action_type="dividend",
                            action_date=date.fromisoformat(str(d["date"])[:10]),
                            value=float(d["value"]),
                            source=self.provider_id,
                        )
                    )

        splits = await self._get_json(f"/splits/{canonical}", {"from": start_date.isoformat()})
        if isinstance(splits, list):
            for s in splits:
                if "date" in s and "split" in s:
                    raw = str(s["split"])
                    parts = raw.split("/")
                    try:
                        denom = float(parts[1]) if len(parts) == 2 else 1.0
                        if denom == 0.0:
                            continue
                        ratio = float(parts[0]) / denom if len(parts) == 2 else 1.0
                    except (ValueError, TypeError):
                        continue
                    actions.append(
                        CorporateAction(
                            symbol=canonical,
                            action_type="split",
                            action_date=date.fromisoformat(str(s["date"])[:10]),
                            value=ratio,
                            raw_value=raw,
                            source=self.provider_id,
                        )
                    )
        return actions


class SECEdgarProvider(BaseFundamentalProvider):
    """Official SEC EDGAR XBRL fundamentals provider for US equities (T1_OFFICIAL)."""

    provider_id = "sec_edgar"

    def __init__(
        self,
        user_agent: str = "FinancialHub research@financialhub.local",
        *,
        cik_map: dict[str, str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.user_agent = user_agent.strip()
        self.cik_map = {k.upper(): v.zfill(10) for k, v in (cik_map or {}).items()}
        self._client = client

    async def fetch_fundamentals(self, symbol: str) -> FundamentalSnapshot | None:
        canonical = CanonicalSymbol.normalize(symbol)
        if canonical.exchange != "US":
            return None
        cik = self.cik_map.get(canonical.code)
        if not cik:
            return None

        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
        headers = {"User-Agent": self.user_agent}
        if self._client is not None:
            resp = await self._client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                data = resp.json()

        us_gaap = data.get("facts", {}).get("us-gaap", {})
        rev_item = self._latest_fact(us_gaap, ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"])
        ni_item = self._latest_fact(us_gaap, ["NetIncomeLoss"])
        filed_dates = [f["filed"] for f in (rev_item, ni_item) if f and f.get("filed")]
        if not filed_dates:
            return None
        filed_str = max(filed_dates)

        end_dates = [f["end"] for f in (rev_item, ni_item) if f and f.get("end")]
        end_str = max(end_dates) if end_dates else None
        return FundamentalSnapshot(
            symbol=str(canonical),
            filed_at=_parse_iso_date_utc(filed_str),
            period_end=date.fromisoformat(end_str[:10]) if end_str else None,
            name=data.get("entityName"),
            revenue=float(rev_item["val"]) if rev_item and "val" in rev_item else None,
            net_income=float(ni_item["val"]) if ni_item and "val" in ni_item else None,
            currency="USD",
            source=self.provider_id,
        )

    @staticmethod
    def _latest_fact(us_gaap: dict[str, Any], tags: list[str]) -> dict[str, Any] | None:
        candidates: list[dict[str, Any]] = []
        for tag in tags:
            units = us_gaap.get(tag, {}).get("units", {})
            usd_facts = units.get("USD") or []
            candidates.extend(f for f in usd_facts if f.get("filed") and f.get("val") is not None)
        if not candidates:
            return None
        candidates.sort(key=lambda x: (x["filed"], x.get("end", "")))
        return candidates[-1]


class AKShareMarketProvider(BaseFundamentalProvider):
    """CN/HK fundamental & Chinese metadata provider backed by AKShare (optional dependency)."""

    provider_id = "akshare"

    def __init__(
        self,
        *,
        fetcher: Callable[[str], dict[str, Any] | None] | None = None,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        self._fetcher = fetcher
        self.rate_limiter = rate_limiter or RateLimiter(min_interval_seconds=0.5)
        self.circuit_breaker = circuit_breaker or CircuitBreaker(failure_threshold=3, recovery_seconds=120.0)

    async def fetch_fundamentals(self, symbol: str) -> FundamentalSnapshot | None:
        canonical = CanonicalSymbol.normalize(symbol)
        if canonical.exchange not in {"SHG", "SHE", "HK"}:
            return None
        if self.circuit_breaker.is_open:
            raise ProviderUnavailableError("AKShare circuit breaker is open.")

        await self.rate_limiter.acquire()
        try:
            raw = await self._fetch_raw(canonical)
            if not raw:
                return None
            self.circuit_breaker.record_success()
            filed_at = raw.get("filed_at") or datetime.now(timezone.utc)
            if isinstance(filed_at, str):
                filed_at = _parse_iso_date_utc(filed_at)
            return FundamentalSnapshot(
                symbol=str(canonical),
                filed_at=filed_at,
                name=raw.get("name"),
                pe_ratio=float(raw["pe_ratio"]) if raw.get("pe_ratio") is not None else None,
                pb_ratio=float(raw["pb_ratio"]) if raw.get("pb_ratio") is not None else None,
                market_cap=float(raw["market_cap"]) if raw.get("market_cap") is not None else None,
                currency="CNY" if canonical.exchange in {"SHG", "SHE"} else "HKD",
                source=self.provider_id,
            )
        except ProviderUnavailableError:
            raise
        except Exception as exc:
            self.circuit_breaker.record_failure()
            raise ProviderUnavailableError(f"AKShare fetch failed: {exc}") from exc

    async def _fetch_raw(self, canonical: CanonicalSymbol) -> dict[str, Any] | None:
        if self._fetcher is not None:
            return self._fetcher(str(canonical))
        try:
            import akshare as ak  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ProviderUnavailableError("akshare package is not installed.") from exc

        def _sync_call() -> dict[str, Any] | None:
            if canonical.exchange in {"SHG", "SHE"}:
                df = ak.stock_individual_info_em(symbol=canonical.code)
                kv = dict(zip(df["item"], df["value"]))
                return {
                    "name": kv.get("股票简称"),  # lang-exempt: AKShare returns Chinese field names
                    "market_cap": kv.get("总市值"),  # lang-exempt: AKShare returns Chinese field names
                }
            return None

        return await asyncio.to_thread(_sync_call)


class FREDMacroProvider(BaseMacroProvider):
    """Official St. Louis Fed FRED API macro provider (optional free API key)."""

    provider_id = "fred"

    def __init__(self, api_key: str = "", *, client: httpx.AsyncClient | None = None) -> None:
        self.api_key = api_key.strip()
        self._client = client

    async def fetch_macro_series(self, series_id: str, country: str = "USA") -> list[MacroPoint]:
        if not self.api_key:
            raise ProviderUnavailableError("FRED_API_KEY is not configured.")
        url = "https://api.stlouisfed.org/fred/series/observations"
        params = {
            "series_id": series_id,
            "api_key": self.api_key,
            "file_type": "json",
            "sort_order": "desc",
            "limit": 24,
        }
        if self._client is not None:
            resp = await self._client.get(url, params=params)
            resp.raise_for_status()
            payload = resp.json()
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                payload = resp.json()

        points: list[MacroPoint] = []
        for obs in payload.get("observations", []):
            if obs.get("value") in (None, "."):
                continue
            obs_date = date.fromisoformat(str(obs["date"])[:10])
            points.append(
                MacroPoint(
                    series_id=series_id,
                    country=country,
                    observation_date=obs_date,
                    published_at=datetime(obs_date.year, obs_date.month, obs_date.day, tzinfo=timezone.utc),
                    value=float(obs["value"]),
                    source=self.provider_id,
                )
            )
        return points


class WorldBankMacroProvider(BaseMacroProvider):
    """Zero-key World Bank official REST macro provider."""

    provider_id = "world_bank"

    def __init__(self, *, client: httpx.AsyncClient | None = None) -> None:
        self._client = client

    async def fetch_macro_series(self, series_id: str, country: str = "CHN") -> list[MacroPoint]:
        url = f"https://api.worldbank.org/v2/country/{country}/indicator/{series_id}"
        params = {"format": "json", "per_page": 20}
        if self._client is not None:
            resp = await self._client.get(url, params=params)
            resp.raise_for_status()
            payload = resp.json()
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                payload = resp.json()

        if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
            return []

        points: list[MacroPoint] = []
        for row in payload[1]:
            if row.get("value") is None or not row.get("date"):
                continue
            year = int(str(row["date"])[:4])
            obs_date = date(year, 12, 31)
            points.append(
                MacroPoint(
                    series_id=series_id,
                    country=country,
                    observation_date=obs_date,
                    published_at=datetime(year, 12, 31, tzinfo=timezone.utc),
                    value=float(row["value"]),
                    source=self.provider_id,
                )
            )
        return points


class MarketDataRegistry:
    """Fuses market OHLCV, optional fundamentals/macro, and local deterministic indicators."""

    def __init__(
        self,
        *,
        market_provider: BaseMarketProvider,
        fundamental_providers: list[BaseFundamentalProvider] | None = None,
        macro_providers: list[BaseMacroProvider] | None = None,
    ) -> None:
        self.market_provider = market_provider
        self.fundamental_providers = fundamental_providers or []
        self.macro_providers = macro_providers or []

    async def get_fundamentals_safe(self, symbol: str) -> tuple[FundamentalSnapshot | None, list[str]]:
        """Query configured fundamental providers with graceful degradation on errors."""
        warnings: list[str] = []
        for prov in self.fundamental_providers:
            try:
                snap = await prov.fetch_fundamentals(symbol)
                if snap is not None:
                    return snap, warnings
            except (ProviderUnavailableError, httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                warnings.append(f"{prov.provider_id}: {exc}")
        return None, warnings

    async def get_macro_safe(
        self, series_id: str, country: str = "USA"
    ) -> tuple[list[MacroPoint], list[str]]:
        """Query configured macro providers with graceful degradation on unconfigured/failed providers."""
        warnings: list[str] = []
        for prov in self.macro_providers:
            try:
                pts = await prov.fetch_macro_series(series_id, country=country)
                if pts:
                    return pts, warnings
            except (ProviderUnavailableError, httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                warnings.append(f"{prov.provider_id}: {exc}")
        return [], warnings

    @staticmethod
    def compute_local_indicators(bars: list[OHLCVBar]) -> dict[str, Any]:
        """Compute deterministic local technical indicators from OHLCVBar history."""
        closes = extract_adjusted_closes(bars)
        return {
            "sma_5": compute_sma(closes, 5),
            "sma_20": compute_sma(closes, 20),
            "rsi_14": compute_rsi(closes, 14),
            "macd": compute_macd(closes),
            "annualized_volatility": compute_annualized_volatility(closes),
            "max_drawdown": compute_max_drawdown(closes),
        }


# =========================================================================
# Main continuous futures (REQ-FH-026)
# =========================================================================


def _akshare_foreign_futures_frame(sina_code: str) -> Any:
    try:
        import akshare as ak  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ProviderUnavailableError("akshare package is not installed.") from exc
    return ak.futures_foreign_hist(symbol=sina_code)


def _frame_rows(frame: Any) -> list[dict[str, Any]]:
    if frame is None:
        return []
    if hasattr(frame, "to_dict"):
        return list(frame.to_dict("records"))
    return [dict(r) for r in frame]


class AKShareFuturesMarketProvider(BaseMarketProvider):
    """Daily OHLCV for main continuous futures ('<ROOT>.CME') from AKShare's Sina foreign futures feed.

    The series is not back-adjusted, so adjusted_close equals close. The latest row is the
    unfinished session, so bars dated on or after the current UTC date are dropped and never cached.
    """

    provider_id = "akshare_futures"
    SINA_CODES: dict[str, str] = {"NQ": "NQ"}

    def __init__(
        self,
        *,
        fetch_frame: Callable[[str], Any] | None = None,
        today_utc: Callable[[], date] | None = None,
    ) -> None:
        self._fetch_frame = fetch_frame or _akshare_foreign_futures_frame
        self._today_utc = today_utc or (lambda: datetime.now(timezone.utc).date())

    async def fetch_ohlcv(self, symbol: str, start_date: date, end_date: date) -> list[OHLCVBar]:
        canonical = CanonicalSymbol.normalize(symbol)
        sina_code = self.SINA_CODES.get(canonical.code) if canonical.exchange == "CME" else None
        if sina_code is None:
            raise ProviderUnavailableError(f"No continuous futures source for {canonical}.")
        try:
            frame = await asyncio.to_thread(self._fetch_frame, sina_code)
        except ProviderUnavailableError:
            raise
        except Exception as exc:  # network / upstream format errors
            raise ProviderUnavailableError(f"AKShare futures history failed: {type(exc).__name__}") from exc

        today = self._today_utc()
        bars: list[OHLCVBar] = []
        for row in _frame_rows(frame):
            try:
                bar_day = date.fromisoformat(str(row["date"])[:10])
                if bar_day >= today or bar_day < start_date or bar_day > end_date:
                    continue
                close = float(row["close"])
                bars.append(
                    OHLCVBar(
                        symbol=str(canonical),
                        bar_timestamp=datetime(bar_day.year, bar_day.month, bar_day.day, tzinfo=timezone.utc),
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=close,
                        adjusted_close=close,
                        volume=int(float(row.get("volume") or 0)),
                        source=self.provider_id,
                    )
                )
            except (KeyError, ValueError, TypeError):
                continue
        return bars


class ExchangeRoutingMarketProvider(BaseMarketProvider):
    """Sends each Canonical Symbol to the provider registered for its exchange suffix, else the default."""

    provider_id = "exchange_routing"

    def __init__(self, default: BaseMarketProvider, routes: dict[str, BaseMarketProvider]) -> None:
        self.default = default
        self.routes = {k.upper(): v for k, v in routes.items()}

    def provider_for(self, symbol: str) -> BaseMarketProvider:
        return self.routes.get(CanonicalSymbol.normalize(symbol).exchange, self.default)

    async def fetch_ohlcv(self, symbol: str, start_date: date, end_date: date) -> list[OHLCVBar]:
        return await self.provider_for(symbol).fetch_ohlcv(symbol, start_date, end_date)

    async def fetch_quote(self, symbol: str) -> QuoteSnapshot | None:
        return await self.provider_for(symbol).fetch_quote(symbol)

    async def fetch_corporate_actions(self, symbol: str, start_date: date) -> list[CorporateAction]:
        return await self.provider_for(symbol).fetch_corporate_actions(symbol, start_date)


def build_default_market_provider(eodhd_api_key: str) -> ExchangeRoutingMarketProvider:
    """EODHD for every exchange except CME continuous futures, which go to AKShare (REQ-FH-026)."""
    return ExchangeRoutingMarketProvider(
        EODHDMarketProvider(api_key=eodhd_api_key),
        {"CME": AKShareFuturesMarketProvider()},
    )
