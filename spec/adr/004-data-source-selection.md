# ADR-004: Multi-Source Market, Macro, News, and Social Media Selection

- **Status:** Accepted
- **Date:** 2026-12-17
- **Deciders:** project-owner

## Context
Empirical probing and subscription verification of the active EODHD account confirmed that `EOD Historical Data`, `Split Data Feed`, `Dividends Data Feed`, `Exchanges List API Data`, `Real-time Quote`, and `News API Data` (with sentiments) are enabled, whereas `Fundamental Data`, `Technical API Data`, `Calendar Data`, `Exchange Details API Data`, `Tick Data`, and `Macro` return HTTP 403. Additionally, EODHD news coverage for Chinese A-shares is sparse, and major Western/Chinese social platforms (Reddit, StockTwits, X, Xueqiu) impose heavy API fees, login walls, or anti-scraping blocks.

## Decision
Adopt a two-wave, pluggable multi-source ingestion plan behind `BaseMarketProvider` and `BaseIntelligenceCollector`:

1. **Wave 1 — Core Market & Fundamentals (`T1_OFFICIAL`)**:
   - **EODHD**: Cross-market EOD OHLCV (`adjusted_close`), real-time snapshots, splits, dividends, and exchange symbol lists (US / HK / SHG / SHE).
   - **Local Deterministic Indicators (`backend/core/`)**: Compute SMA, EMA, RSI, MACD, volatility, and drawdown locally from persisted OHLCV bars (replaces EODHD Technical API at zero cost and ensures quant reproducibility).
   - **SEC EDGAR**: Free official REST JSON (`submissions` & `companyfacts` XBRL) for US fundamentals and point-in-time filing dates (`filed`).
   - **AKShare**: Free open-source Python adapter for A-share/HK Chinese names, PE/PB fundamentals, sector flows, CNINFO announcements, and China NBS/PBoC macro series (strictly behind rate-limiter + circuit breaker).
   - **FRED API & World Bank API**: Official free macroeconomic time series (US/global CPI, GDP, Fed Funds, yields, China macro).

2. **Wave 1 — Multi-Source Intelligence (`T1`/`T2`/`T3`)**:
   - **`T1_OFFICIAL`**: Federal Reserve & ECB official RSS feeds.
   - **`T2_MEDIA`**: EODHD News & Sentiments (US/global English), Sina Finance 7x24 public JSON wire (Chinese real-time macro/policy/market flash), and curated global financial/macro RSS feeds (CNBC, IMF, BIS, World Bank, TradingEconomics) managed via a YAML registry.
   - **`T3_SOCIAL`**:
     - **Hacker News (Algolia API)**: Free official REST for US tech/AI/macro discussions.
     - **Zhihu Open Platform (Official CLI / HTTP API via `Access Secret`)**: Compliant Chinese community sentiment (`search zhihu`) and trending social/economic hotspots (`hot`), replacing fragile login-walled scraping of Xueqiu/Weibo.

3. **Wave 2 — Deferred / Opt-In Extensions**:
   - **GDELT DOC 2.0 / BigQuery**: Async `worker`-only geopolitical and policy event ingestion (never called synchronously due to upstream latency).
   - **Optional Paid/Bridge Social Plugins**: X API (pay-per-use) or self-hosted RSSHub bridge, strictly opt-in behind `BaseIntelligenceCollector`.

## Consequences
- Fills every gap in the current EODHD tier with zero additional mandatory subscription cost.
- Maintains strict compliance (no CAPTCHA/login-wall bypass) and isolates flaky sources via per-collector rate limiting and circuit breakers.
- Requires optional environment credentials (`FRED_API_KEY`, `SEC_EDGAR_USER_AGENT`, `ZHIHU_ACCESS_SECRET`) with graceful degradation when any optional source is unconfigured.
