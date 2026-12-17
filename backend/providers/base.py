"""Abstract provider/collector contracts, rate limiting, and circuit breaker."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from datetime import date

from backend.core.models import (
    CorporateAction,
    CredibilityTier,
    FundamentalSnapshot,
    IntelligenceItem,
    MacroPoint,
    OHLCVBar,
    QuoteSnapshot,
)


class ProviderUnavailableError(RuntimeError):
    """Raised when a provider is unconfigured, rate-limited, or circuit-open."""


class RateLimiter:
    """Simple per-source minimum-interval token bucket."""

    def __init__(self, min_interval_seconds: float = 0.2) -> None:
        if min_interval_seconds < 0:
            raise ValueError("min_interval_seconds must be >= 0")
        self.min_interval_seconds = min_interval_seconds
        self._last_call: float = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        if self.min_interval_seconds == 0:
            return
        async with self._lock:
            now = time.monotonic()
            wait = self.min_interval_seconds - (now - self._last_call)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()


class CircuitBreaker:
    """Per-source circuit breaker preventing repeated hammering of failing upstreams."""

    def __init__(self, failure_threshold: int = 3, recovery_seconds: float = 60.0) -> None:
        if failure_threshold <= 0:
            raise ValueError("failure_threshold must be positive.")
        self.failure_threshold = failure_threshold
        self.recovery_seconds = recovery_seconds
        self.failure_count: int = 0
        self.opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        if (time.monotonic() - self.opened_at) >= self.recovery_seconds:
            # Half-open: allow one probe
            return False
        return True

    def record_success(self) -> None:
        self.failure_count = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.failure_count += 1
        if self.failure_count >= self.failure_threshold:
            self.opened_at = time.monotonic()


class BaseMarketProvider(ABC):
    """Contract for market OHLCV / quote / corporate-action providers."""

    provider_id: str = "base_market"

    @abstractmethod
    async def fetch_ohlcv(
        self, symbol: str, start_date: date, end_date: date
    ) -> list[OHLCVBar]:
        """Fetch historical OHLCV bars for a CanonicalSymbol."""

    async def fetch_quote(self, symbol: str) -> QuoteSnapshot | None:
        return None

    async def fetch_corporate_actions(
        self, symbol: str, start_date: date
    ) -> list[CorporateAction]:
        return []


class BaseFundamentalProvider(ABC):
    """Contract for company fundamental providers (e.g., SEC EDGAR, AKShare)."""

    provider_id: str = "base_fundamental"

    @abstractmethod
    async def fetch_fundamentals(self, symbol: str) -> FundamentalSnapshot | None:
        """Fetch latest point-in-time FundamentalSnapshot for a CanonicalSymbol."""


class BaseMacroProvider(ABC):
    """Contract for macroeconomic time-series providers (e.g., FRED, World Bank)."""

    provider_id: str = "base_macro"

    @abstractmethod
    async def fetch_macro_series(self, series_id: str, country: str = "USA") -> list[MacroPoint]:
        """Fetch macroeconomic series points."""


class BaseIntelligenceCollector(ABC):
    """Contract for all news, RSS, crawler, and social media collectors."""

    source_id: str = "base_collector"
    source_type: str = "rss"
    credibility_tier: CredibilityTier = CredibilityTier.T2_MEDIA

    def __init__(
        self,
        *,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        self.rate_limiter = rate_limiter or RateLimiter(min_interval_seconds=0.1)
        self.circuit_breaker = circuit_breaker or CircuitBreaker(
            failure_threshold=3, recovery_seconds=60.0
        )

    @abstractmethod
    async def collect(self, query: str | None = None, limit: int = 20) -> list[IntelligenceItem]:
        """Collect and normalize raw upstream records into IntelligenceItem objects."""
