# FinancialHub

Personal-first, cloud-ready financial data, multi-source intelligence, and quant-ready platform built with **Python (FastAPI)** and **Vue 3**, governed by a Spec-Driven AI Engineering workflow.

## Core Capabilities
- **Multi-Market Query**: A-shares, Hong Kong, and US equities (`CanonicalSymbol`, e.g., `AAPL.US`, `0700.HK`, `600519.SHG`) with Read-Through local SQLite/PostgreSQL persistence.
- **Multi-Source Intelligence**: Unified collector pipeline for financial APIs, RSS feeds, direct crawlers, and social media (including Zhihu Open Platform) with deterministic credibility tiering (`T1` / `T2` / `T3`).
- **Quant-Ready Export**: Point-in-time (`as_of_ts` UTC) OHLCV + adjusted prices + intelligence datasets exported via REST or Parquet with strict look-ahead bias prevention (`REQ-FH-001`).
- **Beginner-Friendly Vue 3 UI**: Defaults to `Beginner View` (`UIMode.BEGINNER`) with plain-language health cards and `T1`/`T2`/`T3` credibility badges, with one-click toggle to `Pro View` (`UIMode.PRO`).
- **Optional Local LLM Interface**: OpenAI-compatible protocol (defaulting to Ollama `http://localhost:11434/v1`) with `UntrustedTextEnvelope` prompt-injection isolation, tool whitelist, numeric grounding, and Fail-Closed degradation when `LLM_ENABLED=false` or unavailable.

## Quick Start (Local Development)

### 1. Prerequisites
- Python **3.11+**
- Node.js **20+** & npm (for Vue 3 frontend)

### 2. Configure Environment
```bash
cp .env.example .env
# Edit .env and fill in EODHD_API_KEY (and optional FRED_API_KEY / ZHIHU_ACCESS_SECRET).
# Zhihu is called over its HTTP API, so no Zhihu CLI is needed; the app reads the Access Secret
# from ZHIHU_ACCESS_SECRET only (not from the zhihu-cli keychain entry).
# Keep AUTH_ENABLED=false and LLM_ENABLED=false for zero-GPU local mode.
```

### 3. Install Dependencies
```bash
# Backend (FastAPI + Uvicorn + SQLite/PostgreSQL + Pytest)
pip install -e ".[dev,cloud]"

# Optional CN/HK market fundamentals & macro via AKShare
pip install -e ".[cn]"

# Frontend (Vue 3 + TypeScript + Vite)
npm --prefix frontend install
```

### 4. Run Services Locally
Open separate terminals for each service:

```bash
# Terminal 1: FastAPI backend (http://127.0.0.1:8000, Swagger docs at /docs)
uvicorn backend.api.app:app --reload --host 127.0.0.1 --port 8000

# Terminal 2: Vue 3 frontend (http://localhost:5173, proxies /api and /health to :8000)
npm --prefix frontend run dev

# Terminal 3 (optional): Resident background worker for scheduled market & news ingestion.
# It refreshes WORKER_WATCHLIST plus the server Watchlist, and re-syncs each exchange in the
# Instrument Catalog once it is older than 24 hours.
python -m backend.worker.scheduler

# One-off: load the Instrument Catalog (NASDAQ, HKEX, SSE, SZSE) now so search works before
# the worker runs (requires EODHD_API_KEY; about 15,300 instruments, 4 EODHD calls)
python -m backend.worker.catalog_sync
```

### 5. Optional: Attach Local LLM (Ollama)
```bash
# Start Ollama and pull a model, e.g.:
ollama pull qwen2.5:7b
```
Then set in `.env`:
```ini
LLM_ENABLED=true
LLM_BASE_URL=http://localhost:11434/v1
LLM_MODEL=qwen2.5:7b
```

## Cloud Deployment (Docker Compose)

1. Prepare `.env` with strong credentials (never commit `.env`):
   ```ini
   POSTGRES_PASSWORD=<strong-db-password>
   AUTH_ENABLED=true
   AUTH_SECRET=<strong-random-token>
   EODHD_API_KEY=<your-eodhd-key>
   SEC_EDGAR_USER_AGENT="FinancialHub your-email@domain.com"
   ```
2. Build and start PostgreSQL, FastAPI (`api`), resident scheduler (`worker`), and Nginx + Vue 3 (`frontend`):
   ```bash
   docker compose up -d --build
   ```
3. The stack exposes `frontend` on `127.0.0.1:8080` (`api` is internal-only). Put a TLS reverse proxy (Caddy, Traefik, or Cloudflare Tunnel) in front of `127.0.0.1:8080` so Bearer tokens are always transmitted over HTTPS.
4. Open the web UI, enter your `AUTH_SECRET` in the **Cloud API Token** field, and click **Set Token**.

## API Endpoints

Generated from `backend.api.app.create_app()` by `python scripts/gen_docs.py` (REQ-FH-017); do not edit by hand. Interactive docs: `/docs` on a running backend.

GET routes never trigger news collection. On-demand collection goes only through `POST /api/v1/intelligence/refresh`, limited to 6 requests per client per 60 seconds (HTTP 429 + `Retry-After`), even when `AUTH_ENABLED=false` (REQ-FH-018).

<!-- AUTOGEN:api-endpoints -->
| Method | Path |
|---|---|
| `POST` | `/api/v1/analysis/{symbol}` |
| `GET` | `/api/v1/forecast/{symbol}` |
| `GET` | `/api/v1/health` |
| `GET` | `/api/v1/instruments/search` |
| `GET` | `/api/v1/intelligence` |
| `POST` | `/api/v1/intelligence/refresh` |
| `GET` | `/api/v1/market/{symbol}` |
| `GET` | `/api/v1/quant/export` |
| `GET` | `/api/v1/stream/events` |
| `GET` | `/api/v1/watchlist` |
| `GET` | `/api/v1/watchlist/focus` |
| `PUT` | `/api/v1/watchlist/{symbol}` |
| `DELETE` | `/api/v1/watchlist/{symbol}` |
| `GET` | `/health` |
<!-- /AUTOGEN:api-endpoints -->

## Governance & Verification

- Single source of truth: `spec/requirements.yaml` (validated by `spec/req-schema.json`).
- AI agent instructions: `AGENTS.md`.
- Minimal-disclosure spec query helper:
  ```bash
  python scripts/spec_query.py --invariants
  python scripts/spec_query.py --component backend/ai/gateway.py
  python scripts/spec_query.py --list-components
  python scripts/spec_query.py --docs-for backend/worker/scheduler.py   # docs to update with this file
  ```
- Local quality gate (spec authority, secret scan, traceability, anti-hollow-test AST check, documentation sync, and offline pytest suite):
  ```bash
  python scripts/gate.py
  python scripts/gate.py --docs                 # documentation sync only (REQ-FH-014, REQ-FH-017)
  python scripts/gen_docs.py                    # regenerate README endpoint table & .env.example keys (REQ-FH-017)
  ```
- CI (`.github/workflows/governance-gate.yml`) runs the same gate on every pull request (`--base origin/<target>`) and push to `main`, plus the frontend build and Vitest unit tests, so skipping local hooks with `--no-verify` is still caught.
- Enable the git hook once per clone so commits that change mapped code without its docs are rejected (waive with a `Docs-Impact: none - <reason>` commit trailer):
  ```bash
  git config core.hooksPath .githooks
  ```
- Frontend typecheck & production build, and unit tests (pagination, Focus rotation, price-chart scales):
  ```bash
  npm --prefix frontend run build
  npm --prefix frontend test
  ```
- The Beginner View `plain_summary` is one sentence (latest close and change); news lists are paginated client-side, 5-10 items per page (REQ-FH-028, REQ-FH-029); the Pro View chart has 1M/3M/6M/1Y/3Y duration buttons that reload the view with `start_date` (REQ-FH-033).

## Project Layout
- `spec/` — Requirements register, schema, glossary, trace matrix, ADRs, versioned prompts, archive.
- `docs/` — Roadmap, scope lists, invariant enforcement, misuse cases, LLM evaluation plan & logbook.
- `backend/` — FastAPI API, resident worker, deterministic core, market/news providers, storage, AI gateway, quant export.
- `frontend/` — Vue 3 + TypeScript + Vite web app + Nginx production container.
- `tests/` — Deterministic `offline/` tests (blocking) and `live/` integration/eval tests.
- `scripts/` — Local governance and verification gates.
