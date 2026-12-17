"""Deterministic local technical indicators computed from OHLCVBar series.

Replaces paid technical indicator APIs (e.g., EODHD Technical API) with
reproducible, zero-cost, quant-safe calculations.
"""

from __future__ import annotations

import math
from typing import Sequence

from backend.core.models import OHLCVBar


def extract_adjusted_closes(bars: Sequence[OHLCVBar]) -> list[float]:
    """Return adjusted_close values sorted chronologically by bar_timestamp."""
    ordered = sorted(bars, key=lambda b: b.bar_timestamp)
    return [b.adjusted_close for b in ordered]


def compute_sma(prices: Sequence[float], period: int) -> list[float | None]:
    """Simple Moving Average over `period` bars."""
    if period <= 0:
        raise ValueError("SMA period must be positive.")
    result: list[float | None] = []
    running_sum = 0.0
    for idx, price in enumerate(prices):
        running_sum += price
        if idx >= period:
            running_sum -= prices[idx - period]
        if idx + 1 >= period:
            result.append(round(running_sum / period, 6))
        else:
            result.append(None)
    return result


def compute_ema(prices: Sequence[float], period: int) -> list[float | None]:
    """Exponential Moving Average seeded with initial SMA over `period` bars."""
    if period <= 0:
        raise ValueError("EMA period must be positive.")
    n = len(prices)
    if n == 0:
        return []
    result: list[float | None] = [None] * n
    if n < period:
        return result

    k = 2.0 / (period + 1.0)
    ema = sum(prices[:period]) / period
    result[period - 1] = round(ema, 6)
    for idx in range(period, n):
        ema = prices[idx] * k + ema * (1.0 - k)
        result[idx] = round(ema, 6)
    return result


def compute_rsi(prices: Sequence[float], period: int = 14) -> list[float | None]:
    """Wilder's Relative Strength Index (0..100)."""
    if period <= 0:
        raise ValueError("RSI period must be positive.")
    n = len(prices)
    if n == 0:
        return []
    result: list[float | None] = [None] * n
    if n <= period:
        return result

    gains: list[float] = []
    losses: list[float] = []
    for idx in range(1, period + 1):
        delta = prices[idx] - prices[idx - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    def _to_rsi(ag: float, al: float) -> float:
        if al == 0.0:
            return 100.0 if ag > 0.0 else 50.0
        rs = ag / al
        return round(100.0 - (100.0 / (1.0 + rs)), 6)

    result[period] = _to_rsi(avg_gain, avg_loss)
    for idx in range(period + 1, n):
        delta = prices[idx] - prices[idx - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        result[idx] = _to_rsi(avg_gain, avg_loss)
    return result


def compute_macd(
    prices: Sequence[float],
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> dict[str, list[float | None]]:
    """Compute MACD line, signal line, and histogram."""
    if fast_period <= 0 or slow_period <= 0 or signal_period <= 0:
        raise ValueError("MACD periods must be positive.")
    if fast_period >= slow_period:
        raise ValueError("fast_period must be strictly less than slow_period.")

    fast = compute_ema(prices, fast_period)
    slow = compute_ema(prices, slow_period)

    macd_line: list[float | None] = []
    valid_macd_values: list[float] = []
    valid_indices: list[int] = []

    for idx, (f_val, s_val) in enumerate(zip(fast, slow)):
        if f_val is None or s_val is None:
            macd_line.append(None)
        else:
            diff = round(f_val - s_val, 6)
            macd_line.append(diff)
            valid_macd_values.append(diff)
            valid_indices.append(idx)

    signal_line: list[float | None] = [None] * len(prices)
    histogram: list[float | None] = [None] * len(prices)

    if valid_macd_values:
        sig_sub = compute_ema(valid_macd_values, signal_period)
        for orig_idx, m_val, s_val in zip(valid_indices, valid_macd_values, sig_sub):
            if s_val is not None:
                signal_line[orig_idx] = s_val
                histogram[orig_idx] = round(m_val - s_val, 6)

    return {"macd": macd_line, "signal": signal_line, "histogram": histogram}


def compute_annualized_volatility(prices: Sequence[float], trading_days: int = 252) -> float | None:
    """Annualized sample standard deviation of simple daily returns."""
    if trading_days <= 0:
        raise ValueError("trading_days must be positive.")
    if len(prices) < 3:
        return None
    returns: list[float] = []
    for prev, curr in zip(prices[:-1], prices[1:]):
        if prev <= 0:
            return None
        returns.append((curr - prev) / prev)
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return round(math.sqrt(variance) * math.sqrt(trading_days), 6)


def compute_max_drawdown(prices: Sequence[float]) -> float | None:
    """Maximum peak-to-trough drawdown as a negative fraction (e.g., -0.25 for -25%)."""
    if len(prices) < 2:
        return None
    peak = prices[0]
    max_dd = 0.0
    for price in prices[1:]:
        if price > peak:
            peak = price
        elif peak > 0:
            dd = (price - peak) / peak
            if dd < max_dd:
                max_dd = dd
    return round(max_dd, 6)
