# Domain Glossary

One meaning per term. Requirements in `spec/requirements.yaml` and code identifiers must use these exact terms and mappings.

| Domain Term | Definition | Code Constant / Symbol |
|---|---|---|
| Canonical Symbol | Standardized exchange-qualified instrument identifier (`<CODE>.<EXCHANGE>`, e.g., `AAPL.US`, `0700.HK`, `600519.SHG`, `000001.SHE`). | `CanonicalSymbol` |
| OHLCV Bar | One price-volume record for a `CanonicalSymbol` containing `open`, `high`, `low`, `close`, `adjusted_close`, `volume`, and UTC `bar_timestamp`. | `OHLCVBar` |
| Adjusted Close | Split- and dividend-adjusted closing price used for return calculation and quant backtesting. | `adjusted_close` |
| Read-Through Persistence | Query pattern that checks local database first; on miss or staleness, fetches from a `MarketProvider` and persists before returning. | `ReadThroughStore` |
| Market Provider | Pluggable adapter implementing `BaseMarketProvider` to fetch prices, fundamentals, or corporate actions from an external source (e.g., EODHD, AKShare). | `BaseMarketProvider` |
| Intelligence Collector | Pluggable adapter implementing `BaseIntelligenceCollector` to ingest news, RSS, web-crawled articles, or social media posts into `IntelligenceItem`. | `BaseIntelligenceCollector` |
| Intelligence Item | Normalized record of an economic, political, social, or ticker-specific article/post with `source_id`, `credibility_tier`, `published_at` (UTC), `ingested_at` (UTC), `content_hash`, and `raw_text`. | `IntelligenceItem` |
| Credibility Tier | Deterministic trust rank assigned to each intelligence source: `T1_OFFICIAL` (regulators/exchanges/filings), `T2_MEDIA` (established financial/news outlets), `T3_SOCIAL` (forums/social media). | `CredibilityTier` |
| As-Of Timestamp | Exact UTC cutoff timestamp used by quant export queries so no record with `published_at > as_of_ts` or `bar_timestamp > as_of_ts` is ever returned (prevents look-ahead bias). | `as_of_ts` |
| LLM Gateway | OpenAI-compatible HTTP client (defaulting to Ollama `http://localhost:11434/v1`) governed by `LLM_ENABLED` and three-layer defense. | `LLMGateway` |
| Fail-Closed Fallback | Deterministic safe response returned whenever `LLM_ENABLED=false`, an LLM call times out, or LLM output fails schema/grounding validation. | `FailClosedResponse` |
| Untrusted Input Boundary | Explicit isolation wrapper applied to all externally crawled `raw_text` before any LLM prompt assembly to mitigate indirect prompt injection. | `UntrustedTextEnvelope` |
| Beginner View | Default Vue 3 UI presentation mode translating financial ratios and news sentiment into plain-language health cards with mandatory risk disclaimers. | `UIMode.BEGINNER` |
| Pro View | Secondary Vue 3 UI presentation mode exposing full candlesticks, technical overlays, raw fundamentals, and dataset export controls. | `UIMode.PRO` |
| Instrument Catalog | Local table of listed instruments (Canonical Symbol, Asset Class, listing exchange, English name, currency, active flag, UTC last_synced_at) used for search and watchlist validation. | `InstrumentCatalog` |
| Asset Class | Kind of instrument: `EQUITY`, `ETF`, `FUND`, `INDEX`, `COMMODITY`, `FUTURE`, `FX`, `OTHER`. | `AssetClass` |
| Watchlist | Server-persisted list of Canonical Symbols the owner follows; the worker refreshes it together with `WORKER_WATCHLIST`. | `Watchlist` |
| Continuous Futures Contract | Daily price series that always follows the front futures contract of one product (e.g. Nasdaq-100 futures, `NQ.CME`) instead of one fixed expiry; not back-adjusted across rolls. | `AssetClass.FUTURE`, `CONTINUOUS_FUTURES` |
| Roll Date | Day the front quarterly contract of an equity index future is replaced by the next one: 8 calendar days before the third Friday of the contract month. | `roll_date`, `front_quarterly_contract` |
| Focus Item | Intelligence Item (or near-duplicate cluster) whose deterministic relevance score to a Watchlist instrument passes the threshold; shown under "You may want to focus on". | `FocusItem` |
