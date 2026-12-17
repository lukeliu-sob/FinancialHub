# FinancialHub Architecture Blueprint

> Master constraint summary for FinancialHub. This document **summarizes** the architecture and **never overrides** `spec/requirements.yaml` or `spec/adr/`.

## 1. High-Level Topology

```text
                ┌──────────────────────────────┐
                │   Frontend (Vue 3 + Vite)    │
                │  Beginner View / Pro View    │
                └──────────────┬───────────────┘
                               │ REST / WebSocket (SSE)
                               ▼
┌──────────────────────────────────────────────────────────────┐
│                 Backend API (Python / FastAPI)               │
│  auth & rate-limit │ market/news API │ quant API │ AI guard  │
└──────────┬───────────────────┬───────────────────┬───────────┘
           │                   │                   │
           ▼                   ▼                   ▼
┌───────────────────┐ ┌─────────────────┐ ┌────────────────────┐
│  Core Rule Kernel │ │ Storage Layer   │ │ AI Gateway (Opt.)  │
│  (Deterministic)  │ │ SQLAlchemy Async│ │ OpenAI-Compatible  │
│  - Invariants     │ │ SQLite (dev) /  │ │ Default: Ollama    │
│  - Adjustments    │ │ Postgres (cloud)│ │ Fail-Closed when   │
│  - No Look-Ahead  │ │ + Parquet Export│ │ LLM_ENABLED=false  │
└───────────────────┘ └────────▲────────┘ └────────────────────┘
                               │
                               │ Async write / dedup / UTC
┌──────────────────────────────┴───────────────────────────────┐
│         Resident Worker Process (Scheduler / Streams)        │
│   Market Providers (EODHD, AKShare, ...)                     │
│   Intelligence Collectors (EODHD News, RSS, Crawlers, Social)│
└──────────────────────────────────────────────────────────────┘
```

## 2. Key Architectural Constraints

1. **Deterministic Core First**: All financial calculations, price adjustments, credibility tiering, and point-in-time quant filtering live in `backend/core/`. LLM output is advisory only.
2. **Fail-Safe LLM Decoupling**: When `LLM_ENABLED=false` or the OpenAI-compatible endpoint is unreachable, all market, news, and quant features operate normally; AI features fail closed with a clear status.
3. **Read-Through + Resident Ingestion**: On-demand queries read local storage first and fetch/persist on cache miss; scheduled/real-time ingestion runs in a separate `worker` process so slow crawlers never block API latency.
4. **Dual-Mode Storage**: SQLAlchemy async + Alembic supports SQLite locally and PostgreSQL in cloud Docker deployments via `DATABASE_URL`.
5. **Untrusted Content Isolation**: All crawled news and social media posts are tagged with `credibility_tier` (`T1`/`T2`/`T3`) and treated as untrusted data before entering any LLM prompt.
6. **Cloud Security Baseline**: Secrets remain exclusively on the backend (`.env`, never committed). Cloud deployments require authentication and rate-limiting on public endpoints.
