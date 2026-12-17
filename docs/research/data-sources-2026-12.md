# FinancialHub Data Source Research Report

- **Date:** 2026-12-17
- **Scope:** Empirical live probing of existing `EODHD_API_KEY` + evaluation of open-source financial libraries, RSS feeds, direct crawlers, and social media sources across US, HK, and CN A-share markets.
- **Note:** On-demand research reference; does not override `spec/requirements.yaml`.

---

## 1. Empirical Audit of Current EODHD Subscription

Live endpoint probes against `eodhd.com` revealed the exact entitlements of the current paid plan (`100,000 req/day`):

| Endpoint | Live Result | Coverage & Quality Notes |
|---|---|---|
| `/api/eod/{SYMBOL}` | **200 OK** | Covers US (`.US`), HK (`.HK`), Shanghai (`.SHG`), Shenzhen (`.SHE`) with `adjusted_close` and OHLCV. |
| `/api/real-time/{SYMBOL}` | **200 OK** | Snapshot quotes for US and CN (`code, timestamp, open, high, low, close, volume, change_p`). |
| `/api/search/{QUERY}` & `/api/exchanges-list/` | **200 OK (On)** | Global ticker search & full exchange symbol lists (`Exchanges List API Data: On`). |
| `/api/div` & `/api/splits` | **200 OK (On)** | Corporate actions (`Split Data Feed: On`, `Dividends Data Feed: On`). |
| `/api/news` & `/api/sentiments` | **200 OK (On)** | `News API Data: On`. Fresh for US equities (same-day), but **very sparse/stale for A-shares** (e.g., `600519.SHG` latest was 6 months old). |
| `/api/fundamentals/{SYMBOL}` | **403 (Off)** | `Fundamental Data: Off` in current subscription tier. |
| `/api/intraday/` & `/api/ticks/` | **403 (Off)** | `Tick Data: Off` / intraday not included in current subscription tier. |
| `/api/technical/{SYMBOL}` | **403 (Off)** | `Technical API Data: Off`; **should be computed locally** in `backend/core/` from persisted OHLCV bars anyway. |
| `/api/calendar/` & `/api/macro-indicator/` | **403 (Off)** | `Calendar Data: Off`, `Exchange Details API Data: Off`, macro not included. |

**Key takeaway:** EODHD is an excellent, reliable backbone for **global EOD OHLCV + splits/dividends + US news/sentiment**, but **cannot** supply fundamentals, macro indicators, intraday bars, or fresh Chinese A-share news on the current tier.

---

## 2. Recommended Multi-Source Matrix by Credibility Tier

### Tier 1 (`T1_OFFICIAL`) — Official Market, Filings & Macro

| Source | Type | Live Probe | Markets / Data | Cost / Auth | Integration Notes |
|---|---|---|---|---|---|
| **EODHD** | Paid API | 200 OK | US/HK/CN EOD, RT quote, Div/Splits | Paid (active) | Primary cross-market OHLCV backbone. |
| **SEC EDGAR** | Official REST JSON | **200 OK** (376 ms) | US 10-K/10-Q/8-K filings & XBRL financials | Free, no key (requires `User-Agent`) | Fills EODHD's missing US fundamentals with authoritative point-in-time filing dates (`filed` vs `end`), ideal for zero look-ahead bias. |
| **FRED API** | Official REST (`fredapi`) | Established | US/Global macro (CPI, GDP, Fed Funds, Yields) | Free API key | Gold-standard macro time series for both beginners and quant models. |
| **World Bank API** | Official REST JSON | **200 OK** (170 ms) | Global & China annual/macro indicators | Free, no key | Zero-friction fallback for international macro series. |
| **Fed / ECB RSS** | Official RSS | **200 OK** (136 / 914 ms) | Central bank rate decisions, statements, speeches | Free, no key | Zero-noise monetary policy triggers (`federalreserve.gov/feeds/press_all.xml`, `ecb.europa.eu/rss/press.xml`). |
| **AKShare (Official Wrappers)** | Open-source Python | Research verified | CN A-share & HK fundamentals, Chinese names, CNINFO announcements, NBS/PBoC macro, sector flows | Free, no key | Essential for A-share/HK depth; wraps Eastmoney/Sina/CNINFO. Must run behind rate-limiter + circuit breaker (academic/personal use terms). |

### Tier 2 (`T2_MEDIA`) — Global & Chinese Financial / Political / Social News

| Source | Type | Live Probe | Coverage | Cost / Auth | Integration Notes |
|---|---|---|---|---|---|
| **EODHD News + Sentiments** | Paid API | **200 OK** | US & global English market news + pre-computed sentiment | Paid (active) | High freshness for US equities. |
| **Sina Finance 7x24 Wire** | Public JSON feed | **200 OK** (431 ms) | Real-time Chinese macro, policy, A-share/HK/global flash news | Free, no key | Clean JSON (`zhibo.sina.com.cn/api/zhibo/feed?zhibo_id=152`), fills EODHD's Chinese news gap immediately. |
| **Curated Global RSS** | RSS (`feedparser`) | **200 OK** (CNBC 411 ms) | CNBC, IMF, BIS, World Bank, InvestingLive, TradingEconomics | Free, no key | Stable, compliant, easy to add/remove via YAML feed registry. |
| **GDELT DOC 2.0 / BigQuery** | Open Geopolitical DB | **Timed out** (>8 s) | Global political, conflict, tariff, sanctions, social events (100+ languages) | Free (BigQuery 1 TB/mo free) | Do NOT call synchronously. Suitable only for async low-frequency `worker` polling with generous timeout or BigQuery batch export for quant geopolitics. |
| **CNINFO / HKEXnews Direct** | Targeted Crawler | Research verified | Official A-share & HK exchange disclosures | Free (no official public REST) | Prefer AKShare's existing CNINFO wrappers first; only build custom HKEXnews crawler if HK filing depth is needed. |

### Tier 3 (`T3_SOCIAL`) — Social Media & Retail Sentiment

| Source | Official API (2026) | Scraping Feasibility | Live Probe | Recommendation |
|---|---|---|---|---|
| **Hacker News (Algolia API)** | Free, open REST | N/A (official API) | **200 OK** (474 ms) | **Include in Wave 1** for US tech/AI/macro sentiment (`hn.algolia.com/api/v1/`). Zero anti-bot friction. |
| **Zhihu Open Platform** | Official CLI & HTTP API (`Access Secret`) | N/A (official API/CLI) | Official platform verified | **Include in Wave 1** for Chinese community viewpoints (`search zhihu`) and social/policy hotspots (`hot`). Compliant, zero anti-scraping hacks. |
| **StockTwits** | Enterprise/partner gated | Moderate (headless/proxy) | **403 Forbidden** | **Defer**; direct public endpoint blocked. |
| **Reddit** | Heavily restricted / phasing out public API | Low (403 Cloudflare + legal risk) | — | **Defer** unless approved via non-commercial researcher program. |
| **X (Twitter)** | Pay-per-use (`$0.005/post read`) | Very low | — | **Optional opt-in plugin** only if user funds API credits; never scrape. |
| **Xueqiu / Eastmoney Guba** | Closed | Low–Moderate (login walls, PIPL/compliance risk) | — | **Defer / Opt-in plugin**; do not block core architecture on fragile login-walled scraping. |
| **Self-hosted RSSHub (Optional)** | Open-source bridge | Depends on upstream route | — | Good future adapter behind `BaseIntelligenceCollector` if user wants unified RSS over selected public channels. |

---

## 3. Recommended Rollout Grouping (For Spec & ADR-004 Approval)

1. **Wave 1 (Zero-Friction, High-Reliability Core)**:
   - **Market**: `EODHD` (US/HK/CN EOD + RT + Div/Splits) + `AKShare` (A-share/HK Chinese metadata, PE/PB fundamentals, sector flows) + `SEC EDGAR` (US XBRL fundamentals & filings) + local deterministic technical indicators (`backend/core/`).
   - **Macro**: `FRED API` (free key) + `World Bank API` + `AKShare` China macro.
   - **Intelligence (`T1`/`T2`/`T3`)**: `Fed/ECB RSS` (`T1`) + `EODHD News` (`T2`) + `Sina 7x24 CN Wire` (`T2`) + `CNBC/IMF/BIS RSS` (`T2`) + `Hacker News Algolia` (`T3`) + `Zhihu Open Platform CLI/API` (`T3`).
2. **Wave 2 (Async Geopolitics & Opt-in Social)**:
   - `GDELT` (worker-only async batch / BigQuery for political & social macro events).
   - Optional `X API` (pay-per-use) or `RSSHub` bridge plugins under `backend/providers/news/`.
