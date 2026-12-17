"""Offline unit & adversarial tests for M3.1 indicators and M3.2 market providers (REQ-FH-008)."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
import pytest

from backend.core.indicators import (
    compute_annualized_volatility,
    compute_ema,
    compute_macd,
    compute_max_drawdown,
    compute_rsi,
    compute_sma,
    extract_adjusted_closes,
)
from backend.core.models import OHLCVBar
from backend.providers.base import CircuitBreaker, ProviderUnavailableError, RateLimiter
from backend.providers.market.registry import (
    AKShareMarketProvider,
    EODHDMarketProvider,
    FREDMacroProvider,
    MarketDataRegistry,
    SECEdgarProvider,
    WorldBankMacroProvider,
)


def _make_bars(closes: list[float], *, reverse: bool = False) -> list[OHLCVBar]:
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    bars = [
        OHLCVBar(
            symbol="AAPL.US",
            bar_timestamp=base + timedelta(days=i),
            open=c,
            high=c + 1.0,
            low=max(c - 1.0, 0.0),
            close=c + 0.5,  # distinct from adjusted_close to verify adjusted_close is used
            adjusted_close=c,
            volume=1000 + i,
            source="test",
        )
        for i, c in enumerate(closes)
    ]
    return list(reversed(bars)) if reverse else bars


# ---------------------------------------------------------------------------
# Technical Indicators (backend/core/indicators.py)
# ---------------------------------------------------------------------------


def test_extract_adjusted_closes_sorts_unsorted_bars_chronologically() -> None:
    bars = _make_bars([10.0, 20.0, 30.0, 40.0], reverse=True)
    # Shuffle further: [40, 20, 10, 30]
    scrambled = [bars[0], bars[2], bars[3], bars[1]]
    closes = extract_adjusted_closes(scrambled)
    assert closes == [10.0, 20.0, 30.0, 40.0]


def test_compute_sma_exact_and_edge_cases() -> None:
    assert compute_sma([], 5) == []
    assert compute_sma([10.0, 20.0], 5) == [None, None]
    assert compute_sma([10.0, 20.0, 30.0], 1) == [10.0, 20.0, 30.0]
    assert compute_sma([10.0, 20.0, 30.0, 40.0, 50.0], 3) == [None, None, 20.0, 30.0, 40.0]
    assert compute_sma([5.0, 5.0, 5.0, 5.0], 2) == [None, 5.0, 5.0, 5.0]

    with pytest.raises(ValueError, match="positive"):
        compute_sma([1.0, 2.0], 0)
    with pytest.raises(ValueError, match="positive"):
        compute_sma([1.0, 2.0], -3)


def test_compute_ema_seeded_with_sma_and_edge_cases() -> None:
    assert compute_ema([], 3) == []
    assert compute_ema([10.0, 20.0], 3) == [None, None]
    assert compute_ema([10.0, 20.0, 30.0], 1) == [10.0, 20.0, 30.0]

    # period=3 -> k = 2/(3+1) = 0.5
    # seed at idx 2 = (10+20+30)/3 = 20.0
    # idx 3: 40*0.5 + 20*0.5 = 30.0
    # idx 4: 50*0.5 + 30*0.5 = 40.0
    assert compute_ema([10.0, 20.0, 30.0, 40.0, 50.0], 3) == [None, None, 20.0, 30.0, 40.0]
    assert compute_ema([7.5, 7.5, 7.5, 7.5], 3) == [None, None, 7.5, 7.5]

    with pytest.raises(ValueError, match="positive"):
        compute_ema([1.0, 2.0], 0)
    with pytest.raises(ValueError, match="positive"):
        compute_ema([1.0, 2.0], -2)


def test_compute_rsi_flat_monotonic_and_wilder_smoothing() -> None:
    assert compute_rsi([], 14) == []
    assert compute_rsi([100.0] * 14, 14) == [None] * 14

    # Flat prices -> avg_gain=0, avg_loss=0 -> 50.0
    flat = compute_rsi([100.0] * 6, period=3)
    assert flat == [None, None, None, 50.0, 50.0, 50.0]

    # Strictly increasing -> avg_loss=0, avg_gain>0 -> 100.0
    up = compute_rsi([10.0, 11.0, 12.0, 13.0, 14.0], period=3)
    assert up == [None, None, None, 100.0, 100.0]

    # Strictly decreasing -> avg_gain=0, avg_loss>0 -> 0.0
    down = compute_rsi([14.0, 13.0, 12.0, 11.0, 10.0], period=3)
    assert down == [None, None, None, 0.0, 0.0]

    # Mixed series with period=2:
    # deltas: +2, -1, +1 -> idx 2: ag=1.0, al=0.5, rs=2.0 -> 100 - 100/3 = 66.666667
    # idx 3: ag=(1*1 + 1)/2 = 1.0, al=(0.5*1 + 0)/2 = 0.25, rs=4.0 -> 80.0
    mixed = compute_rsi([10.0, 12.0, 11.0, 12.0], period=2)
    assert mixed[0] is None and mixed[1] is None
    assert mixed[2] == pytest.approx(66.666667, abs=1e-6)
    assert mixed[3] == pytest.approx(80.0, abs=1e-6)

    with pytest.raises(ValueError, match="positive"):
        compute_rsi([1.0, 2.0, 3.0], period=0)
    with pytest.raises(ValueError, match="positive"):
        compute_rsi([1.0, 2.0, 3.0], period=-5)


def test_compute_macd_alignment_flat_and_validation() -> None:
    # Flat prices -> 0.0 after warmup
    res_flat = compute_macd([50.0] * 10, fast_period=2, slow_period=4, signal_period=3)
    assert len(res_flat["macd"]) == 10
    assert len(res_flat["signal"]) == 10
    assert len(res_flat["histogram"]) == 10
    # First non-None macd at slow_period - 1 = 3
    assert all(v is None for v in res_flat["macd"][:3])
    assert all(v == 0.0 for v in res_flat["macd"][3:])
    # First non-None signal at slow_period + signal_period - 2 = 5
    assert all(v is None for v in res_flat["signal"][:5])
    assert all(v == 0.0 for v in res_flat["signal"][5:])
    assert all(v == 0.0 for v in res_flat["histogram"][5:])

    # Trending series: histogram == round(macd - signal, 6)
    prices = [100.0 + i * 1.5 + (i % 3) for i in range(40)]
    res = compute_macd(prices, fast_period=12, slow_period=26, signal_period=9)
    assert res["macd"][24] is None
    assert res["macd"][25] is not None
    assert res["signal"][32] is None
    assert res["signal"][33] is not None
    for m, s, h in zip(res["macd"], res["signal"], res["histogram"]):
        if s is not None:
            assert m is not None
            assert h == pytest.approx(round(m - s, 6), abs=1e-6)
        else:
            assert h is None

    with pytest.raises(ValueError):
        compute_macd(prices, fast_period=0, slow_period=26, signal_period=9)
    with pytest.raises(ValueError):
        compute_macd(prices, fast_period=12, slow_period=0, signal_period=9)
    with pytest.raises(ValueError):
        compute_macd(prices, fast_period=12, slow_period=26, signal_period=0)
    with pytest.raises(ValueError):
        compute_macd(prices, fast_period=26, slow_period=26, signal_period=9)
    with pytest.raises(ValueError):
        compute_macd(prices, fast_period=30, slow_period=26, signal_period=9)


def test_compute_annualized_volatility_edge_cases() -> None:
    assert compute_annualized_volatility([]) is None
    assert compute_annualized_volatility([100.0]) is None
    assert compute_annualized_volatility([100.0, 105.0]) is None
    assert compute_annualized_volatility([100.0, 100.0, 100.0]) == 0.0
    assert compute_annualized_volatility([0.0, 100.0, 105.0]) is None
    assert compute_annualized_volatility([100.0, -5.0, 105.0]) is None

    # Returns: +10% (0.1), -10% (-0.1) -> mean=0, sample var=(0.01+0.01)/1=0.02
    # std = sqrt(0.02), annualized = sqrt(0.02) * sqrt(252)
    expected = round(math.sqrt(0.02) * math.sqrt(252), 6)
    assert compute_annualized_volatility([100.0, 110.0, 99.0]) == pytest.approx(expected, abs=1e-6)


def test_compute_max_drawdown_edge_cases() -> None:
    assert compute_max_drawdown([]) is None
    assert compute_max_drawdown([100.0]) is None
    assert compute_max_drawdown([100.0, 100.0, 100.0]) == 0.0
    assert compute_max_drawdown([100.0, 110.0, 125.0]) == 0.0
    # Peak 100 -> 50 (-0.5), then 120 -> 90 (-0.25); worst is -0.5
    assert compute_max_drawdown([100.0, 50.0, 120.0, 90.0]) == pytest.approx(-0.5, abs=1e-6)
    # Leading zero followed by peak and trough
    assert compute_max_drawdown([0.0, 100.0, 60.0]) == pytest.approx(-0.4, abs=1e-6)


# ---------------------------------------------------------------------------
# EODHDMarketProvider
# ---------------------------------------------------------------------------


async def test_eodhd_unconfigured_key_raises() -> None:
    provider = EODHDMarketProvider(api_key="   ")
    with pytest.raises(ProviderUnavailableError, match="EODHD_API_KEY"):
        await provider.fetch_ohlcv("AAPL.US", date(2026, 1, 1), date(2026, 1, 10))


async def test_eodhd_fetch_ohlcv_quote_and_corporate_actions() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/eod/AAPL.US"):
            return httpx.Response(
                200,
                json=[
                    {
                        "date": "2026-01-02",
                        "open": 100.0,
                        "high": 105.0,
                        "low": 99.0,
                        "close": 104.0,
                        "adjusted_close": 103.5,
                        "volume": 500000,
                    },
                    {
                        # Malformed row (high < low) must be skipped safely
                        "date": "2026-01-03",
                        "open": 100.0,
                        "high": 90.0,
                        "low": 95.0,
                        "close": 92.0,
                        "adjusted_close": 92.0,
                        "volume": 100,
                    },
                ],
            )
        if path.endswith("/real-time/AAPL.US"):
            return httpx.Response(
                200,
                json={
                    "timestamp": 1767312000,
                    "close": 104.25,
                    "open": 101.0,
                    "high": "NA",
                    "low": 100.5,
                    "previousClose": 100.0,
                    "change": 4.25,
                    "change_p": 4.25,
                    "volume": 123456,
                },
            )
        if path.endswith("/real-time/0700.HK"):
            return httpx.Response(200, json={"close": "NA"})
        if path.endswith("/div/AAPL.US"):
            return httpx.Response(200, json=[{"date": "2026-02-01", "value": 0.25}])
        if path.endswith("/splits/AAPL.US"):
            return httpx.Response(200, json=[{"date": "2020-08-31", "split": "4/1"}])
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = EODHDMarketProvider(
            api_key="test-token",
            client=client,
            rate_limiter=RateLimiter(min_interval_seconds=0),
        )
        bars = await provider.fetch_ohlcv("aapl.us", date(2026, 1, 1), date(2026, 1, 10))
        assert len(bars) == 1
        assert bars[0].symbol == "AAPL.US"
        assert bars[0].adjusted_close == 103.5
        assert bars[0].bar_timestamp == datetime(2026, 1, 2, tzinfo=timezone.utc)

        quote = await provider.fetch_quote("AAPL.US")
        assert quote is not None
        assert quote.price == 104.25
        assert quote.high is None
        assert quote.quote_timestamp.tzinfo == timezone.utc

        na_quote = await provider.fetch_quote("0700.HK")
        assert na_quote is None

        actions = await provider.fetch_corporate_actions("AAPL.US", date(2020, 1, 1))
        assert len(actions) == 2
        div = next(a for a in actions if a.action_type == "dividend")
        split = next(a for a in actions if a.action_type == "split")
        assert div.value == 0.25
        assert split.value == 4.0
        assert split.raw_value == "4/1"


async def test_eodhd_fetch_ohlcv_null_adjusted_close_falls_back_to_close() -> None:
    """Adversarial: explicit null adjusted_close in JSON should fall back to close, not drop the bar."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "date": "2026-01-05",
                    "open": 50.0,
                    "high": 52.0,
                    "low": 49.0,
                    "close": 51.0,
                    "adjusted_close": None,
                    "volume": 2000,
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = EODHDMarketProvider(
            api_key="test-token",
            client=client,
            rate_limiter=RateLimiter(min_interval_seconds=0),
        )
        bars = await provider.fetch_ohlcv("AAPL.US", date(2026, 1, 1), date(2026, 1, 10))
        assert len(bars) == 1
        assert bars[0].adjusted_close == 51.0


# ---------------------------------------------------------------------------
# SECEdgarProvider
# ---------------------------------------------------------------------------


async def test_sec_edgar_xbrl_parsing_and_non_us_filtering() -> None:
    captured_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        return httpx.Response(
            200,
            json={
                "entityName": "Apple Inc.",
                "facts": {
                    "us-gaap": {
                        "Revenues": {
                            "units": {
                                "USD": [
                                    {"filed": "2025-11-01", "end": "2025-09-27", "val": 391035000000},
                                    {"filed": "2026-11-02", "end": "2026-09-26", "val": 415000000000},
                                ]
                            }
                        },
                        "NetIncomeLoss": {
                            "units": {
                                "USD": [
                                    {"filed": "2026-11-02", "end": "2026-09-26", "val": 102000000000},
                                ]
                            }
                        },
                    }
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        edgar = SECEdgarProvider(
            user_agent="FinancialHub qa@financialhub.local",
            cik_map={"AAPL": "320193"},
            client=client,
        )
        # Non-US & unmapped symbols must return None without hitting HTTP
        assert await edgar.fetch_fundamentals("0700.HK") is None
        assert await edgar.fetch_fundamentals("MSFT.US") is None
        assert len(captured_headers) == 0

        snap = await edgar.fetch_fundamentals("AAPL.US")
        assert snap is not None
        assert snap.symbol == "AAPL.US"
        assert snap.name == "Apple Inc."
        assert snap.revenue == 415000000000.0
        assert snap.net_income == 102000000000.0
        assert snap.filed_at == datetime(2026, 11, 2, tzinfo=timezone.utc)
        assert snap.period_end == date(2026, 9, 26)
        assert snap.currency == "USD"
        assert captured_headers[0]["user-agent"] == "FinancialHub qa@financialhub.local"


async def test_sec_edgar_picks_latest_revenue_across_asc606_tags_without_lookahead() -> None:
    """Adversarial (REQ-FH-001/008): when a filer migrated from Revenues to ASC 606 tag,
    _latest_fact must pick the newest filed fact across all candidate tags and never stamp
    2026 NetIncomeLoss with a stale 2018 filed_at."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "entityName": "LegacyTag Corp",
                "facts": {
                    "us-gaap": {
                        "Revenues": {
                            "units": {
                                "USD": [
                                    {"filed": "2018-11-05", "end": "2018-09-29", "val": 265000000000},
                                ]
                            }
                        },
                        "RevenueFromContractWithCustomerExcludingAssessedTax": {
                            "units": {
                                "USD": [
                                    {"filed": "2026-11-02", "end": "2026-09-26", "val": 420000000000},
                                ]
                            }
                        },
                        "NetIncomeLoss": {
                            "units": {
                                "USD": [
                                    {"filed": "2026-11-02", "end": "2026-09-26", "val": 105000000000},
                                ]
                            }
                        },
                    }
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        edgar = SECEdgarProvider(cik_map={"AAPL": "0000320193"}, client=client)
        snap = await edgar.fetch_fundamentals("AAPL.US")
        assert snap is not None
        assert snap.revenue == 420000000000.0
        assert snap.filed_at == datetime(2026, 11, 2, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# AKShare, FRED, WorldBank & MarketDataRegistry Degradation
# ---------------------------------------------------------------------------


async def test_akshare_injected_fetcher_and_circuit_breaker() -> None:
    calls = 0

    def flaky_fetcher(symbol: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if symbol == "600519.SHG":
            return {"name": "贵州茅台", "pe_ratio": 25.4, "market_cap": 2_000_000_000_000, "filed_at": "2026-06-01"}  # lang-exempt: AKShare Chinese name fixture
        raise RuntimeError("upstream reset")

    ak = AKShareMarketProvider(
        fetcher=flaky_fetcher,
        rate_limiter=RateLimiter(min_interval_seconds=0),
        circuit_breaker=CircuitBreaker(failure_threshold=2, recovery_seconds=60.0),
    )

    assert await ak.fetch_fundamentals("AAPL.US") is None
    snap = await ak.fetch_fundamentals("600519.SHG")
    assert snap is not None
    assert snap.currency == "CNY"
    assert snap.name == "贵州茅台"  # lang-exempt: AKShare Chinese name fixture
    assert snap.pe_ratio == 25.4

    # Two consecutive failures open the circuit breaker
    for _ in range(2):
        with pytest.raises(ProviderUnavailableError, match="AKShare fetch failed"):
            await ak.fetch_fundamentals("0700.HK")

    calls_before_open = calls
    with pytest.raises(ProviderUnavailableError, match="circuit breaker is open"):
        await ak.fetch_fundamentals("0700.HK")
    assert calls == calls_before_open


async def test_fred_and_worldbank_macro_providers() -> None:
    unconfigured_fred = FREDMacroProvider(api_key="")
    with pytest.raises(ProviderUnavailableError, match="FRED_API_KEY"):
        await unconfigured_fred.fetch_macro_series("CPIAUCSL")

    def handler(request: httpx.Request) -> httpx.Response:
        if "stlouisfed.org" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "observations": [
                        {"date": "2026-11-01", "value": "315.4"},
                        {"date": "2026-10-01", "value": "."},
                    ]
                },
            )
        if "worldbank.org" in str(request.url):
            return httpx.Response(
                200,
                json=[
                    {"page": 1},
                    [
                        {"date": "2025", "value": 5.2},
                        {"date": "2024", "value": None},
                    ],
                ],
            )
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        fred = FREDMacroProvider(api_key="test-fred-key", client=client)
        fred_pts = await fred.fetch_macro_series("CPIAUCSL", country="USA")
        assert len(fred_pts) == 1
        assert fred_pts[0].value == 315.4
        assert fred_pts[0].published_at == datetime(2026, 11, 1, tzinfo=timezone.utc)

        wb = WorldBankMacroProvider(client=client)
        wb_pts = await wb.fetch_macro_series("NY.GDP.MKTP.KD.ZG", country="CHN")
        assert len(wb_pts) == 1
        assert wb_pts[0].value == 5.2
        assert wb_pts[0].observation_date == date(2025, 12, 31)


async def test_market_data_registry_graceful_degradation_and_local_indicators() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "data.sec.gov" in str(request.url):
            return httpx.Response(503, text="SEC temporarily unavailable")
        if "worldbank.org" in str(request.url):
            return httpx.Response(
                200,
                json=[{"page": 1}, [{"date": "2025", "value": 2.8}]],
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        eodhd = EODHDMarketProvider(api_key="", client=client)
        edgar = SECEdgarProvider(cik_map={"AAPL": "320193"}, client=client)
        ak_fallback = AKShareMarketProvider(
            fetcher=lambda _sym: None,
            rate_limiter=RateLimiter(min_interval_seconds=0),
        )
        fred_unconfigured = FREDMacroProvider(api_key="", client=client)
        wb = WorldBankMacroProvider(client=client)

        registry = MarketDataRegistry(
            market_provider=eodhd,
            fundamental_providers=[edgar, ak_fallback],
            macro_providers=[fred_unconfigured, wb],
        )

        # SEC returns 503 -> registry degrades gracefully and records warning
        snap, fund_warnings = await registry.get_fundamentals_safe("AAPL.US")
        assert snap is None
        assert len(fund_warnings) == 1
        assert "sec_edgar" in fund_warnings[0]

        # FRED unconfigured -> degrades gracefully to World Bank with warning
        macro_pts, macro_warnings = await registry.get_macro_safe("FP.CPI.TOTL.ZG", country="USA")
        assert len(macro_pts) == 1
        assert macro_pts[0].source == "world_bank"
        assert macro_pts[0].value == 2.8
        assert len(macro_warnings) == 1
        assert "fred" in macro_warnings[0]

        # Local indicators work on unsorted OHLCV bars
        bars = _make_bars([100.0 + i for i in range(30)], reverse=True)
        indicators = registry.compute_local_indicators(bars)
        assert set(indicators.keys()) == {
            "sma_5",
            "sma_20",
            "rsi_14",
            "macd",
            "annualized_volatility",
            "max_drawdown",
        }
        assert indicators["sma_5"][-1] == pytest.approx(127.0, abs=1e-6)
        assert indicators["rsi_14"][-1] == 100.0
        assert indicators["max_drawdown"] == 0.0
