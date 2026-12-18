# Scope Lists (Draft for Human Negotiation)

## Must Do
- Multi-market (US / HK / CN A-shares) instrument query with automatic local Read-Through Persistence.
- Decoupled `MarketProvider` and `IntelligenceCollector` layers supporting EODHD, open-source datasets, RSS, crawlers, and social media.
- Credibility tiering (`T1_OFFICIAL`, `T2_MEDIA`, `T3_SOCIAL`) and UTC timestamps on all ingested intelligence.
- Quant-ready export (REST + Parquet/DataFrame) with deterministic `as_of_ts` look-ahead bias prevention (`REQ-FH-001`).
- Clean, beginner-friendly Vue 3 UI (`Beginner View` default + `Pro View` toggle) with mandatory disclaimers (`REQ-FH-004`).
- OpenAI-compatible LLM Gateway defaulting to Ollama with full Fail-Closed degradation when no LLM is running (`REQ-FH-002`).
- Cloud-ready Docker Compose packaging with authentication and rate limiting (`REQ-FH-007`).

## Must Not Do
- Must NOT send private/sensitive financial analysis to closed-source external LLM APIs by default.
- Must NOT bypass CAPTCHAs, paywalls, or authentication walls when crawling external sources.
- Must NOT let LLM output modify database state, bypass deterministic invariants, or fabricate ungrounded market figures.
- Must NOT commit `.env` secrets or expose provider API keys to the Vue frontend.
- Must NOT present experimental news-trend predictions as guaranteed investment advice.

## Out of Scope (Current Stage)
- Automated live trade execution / brokerage order routing (quant interfaces are read/export-only).
- Multi-tenant SaaS billing, user registration, or enterprise RBAC (single-owner auth is sufficient for now).
- High-frequency microsecond tick storage (real-time streaming aggregates to 1-minute/daily bars for persistence).

## Deferred
- Company / product descriptions on product cards (draft REQ-FH-032, suspended and withdrawn 2026-12-18): no affordable English description source for all markets.

## Proposed Additions (2026-12-17, pending approval of REQ-FH-019..023)
- Must Do: complete NASDAQ Instrument Catalog with English search, extensible to HKEX and other exchanges.
- Must Do: server-persisted Watchlist shared by the UI and the resident worker.
- Must Do: English-only code, UI and documentation (REQ-FH-019).
- Should Do: deterministic, explainable Focus Items ranking news against the Watchlist without an LLM.
- Later: indices and main continuous futures contracts (no specific expiries).

