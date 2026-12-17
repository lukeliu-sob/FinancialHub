# ADR-003: Unified Market/Intelligence Provider Layer and Credibility Tiers

- **Status:** Accepted
- **Date:** 2026-12-17
- **Deciders:** project-owner

## Context
FinancialHub will ingest data from heterogeneous sources: paid financial APIs (EODHD), open-source financial libraries (e.g., AKShare, FRED), RSS feeds, direct web crawlers, and social media. Sources vary wildly in stability, anti-bot posture, language, and trustworthiness.

## Decision
1. **Two Abstract Plugin Registries**:
   - `backend/providers/market/`: `BaseMarketProvider` returning normalized `OHLCVBar` and fundamental snapshots keyed by `CanonicalSymbol`.
   - `backend/providers/news/`: `BaseIntelligenceCollector` returning normalized `IntelligenceItem` records.
2. **Mandatory Credibility Tiers**: Every `IntelligenceItem` is tagged deterministically by its collector with `T1_OFFICIAL`, `T2_MEDIA`, or `T3_SOCIAL`.
3. **Time & Isolation Discipline**:
   - All timestamps are normalized to UTC (`published_at`, `ingested_at`, `bar_timestamp`).
   - Each collector runs with per-source rate limiting and circuit breaking so one failing crawler or social media API change never disrupts other sources or the API server.

## Consequences
- New sources discovered during data source research can be added as isolated plugins without modifying core storage, quant export, or frontend contracts.
- Beginner UI and quant feature pipelines can filter or weight information by credibility tier.
