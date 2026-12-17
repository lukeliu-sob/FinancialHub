# FinancialHub

Personal-first, cloud-ready financial data, multi-source intelligence, and quant-ready platform built with **Python (FastAPI)** and **Vue 3**, governed by a Spec-Driven AI Engineering workflow.

## Core Capabilities (Planned)
- **Multi-Market Query**: A-shares, Hong Kong, and US equities (prices, fundamentals, indicators) with automatic local persistence.
- **Multi-Source Intelligence**: Unified collector pipeline for financial APIs, RSS feeds, direct crawlers, and social media with credibility tiering (`T1` / `T2` / `T3`).
- **Quant-Ready Export**: Point-in-time (`as_of_timestamp` UTC) OHLCV + adjusted prices + sentiment datasets exported via REST or Parquet with strict look-ahead bias prevention.
- **Beginner-Friendly Vue 3 UI**: Progressive disclosure (plain-language cards by default, toggleable pro charts/indicators).
- **Optional Local LLM Interface**: OpenAI-compatible protocol (defaulting to Ollama) with strict Tool Calling and fail-closed degradation when no LLM is available.

## Governance & Workflow
- Single source of truth: `spec/requirements.yaml` (validated by `spec/req-schema.json`).
- AI agent instructions: `AGENTS.md`.
- Minimal-disclosure spec query helper:
  ```bash
  python scripts/spec_query.py --invariants
  python scripts/spec_query.py --component backend/ai/gateway.py
  python scripts/spec_query.py --list-components
  ```
- Local quality gate:
  ```bash
  python scripts/gate.py
  ```

## Project Layout
- `spec/` — Requirements register, schema, glossary, trace matrix, ADRs, versioned prompts, archive.
- `docs/` — Scope lists, invariant enforcement, misuse cases, LLM evaluation plan & logbook, AI use log.
- `backend/` — FastAPI API, resident worker, deterministic core, market/news providers, storage, AI gateway, quant export.
- `frontend/` — Vue 3 + TypeScript + Vite web app.
- `tests/` — Deterministic `offline/` tests (blocking) and `live/` integration/eval tests.
- `scripts/` — Local governance and verification gates.
