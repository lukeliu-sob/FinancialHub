# FinancialHub Dashboard Redesign and Intelligence Refresh Design

> Status: **Implemented** (built per the reviewed plan; passes the offline gate and the frontend build)
> Date: 2026-12-17
> Related existing requirements: `REQ-FH-004`, `REQ-FH-006`, `REQ-FH-009`, `REQ-FH-010` (all `implemented`; this change stays backward compatible and does not modify any approved `statement` or `fit_criterion`)
> New requirements (approved by the project owner on 2026-12-17): `REQ-FH-015` (worker ingests per watchlist symbol each cycle), `REQ-FH-016` (intelligence list filters and `POST /api/v1/intelligence/refresh`), `REQ-FH-018` (no GET-triggered ingestion; refresh endpoint rate-limited per client)
> UI labels in this document were translated to English under `REQ-FH-019`.

---

## 1. Background and diagnosis

The local database (`data/financialhub.db`) already held 61 intelligence items (`fed_press_rss` 20, `sina_7x24` 20, `eodhd_news` 20, `hacker_news` 1), but the frontend showed no news at all. Root causes:

1. **Collectors did not pull per-symbol news**: `backend/worker/scheduler.py` only called `pipeline.run_once()` without arguments, so every item was market-wide/macro (`related_symbols` empty or unrelated). The preset symbols `AAPL.US`, `0700.HK` and `600519.SHG` each matched `0` items.
2. **The frontend never used the market-wide intelligence API**: `GET /api/v1/market/{symbol}` filters strictly by `related_symbols`, and `App.vue` never called `GET /api/v1/intelligence`, so all 61 stored macro/media/social items were invisible.
3. **The API had no on-demand or manual refresh**: `app.state.pipeline` defaulted to `None` in `create_app()`, so there was neither per-symbol ingestion nor a manual refresh endpoint.
4. **Single-page information architecture**: one top bar mixed the token input, symbol search and view toggle, with no separate News Hub or Watchlist views.

---

## 2. Backend design (connecting ingestion and refresh)

### 2.1 Shared collector factory
- A shared builder (`build_default_pipeline(db, settings)` in `backend/providers/news/pipeline.py`) is reused by `backend/worker/scheduler.py` and `backend/api/app.py` to avoid duplicated configuration.
- Wave 1 collectors mounted by default:
  - `T1_OFFICIAL`: `fed_press_rss` (Federal Reserve RSS)
  - `T2_MEDIA`: `cnbc_markets_rss`, `sina_7x24`, and `eodhd_news` when `EODHD_API_KEY` is configured
  - `T3_SOCIAL`: `hacker_news`, and `zhihu_open` when `ZHIHU_ACCESS_SECRET` is configured (Zhihu Open Platform HTTP API since 2026-12-17; no CLI needed)

### 2.2 Manual/on-demand refresh endpoint: `POST /api/v1/intelligence/refresh`
- **Request body (optional JSON)**:
  ```json
  {
    "symbol": "AAPL.US",
    "limit_per_source": 20
  }
  ```
  - `symbol` null or omitted: run market-wide/macro ingestion (`pipeline.run_once(query=None, limit_per_source=...)`).
  - `symbol` present: validate with `CanonicalSymbol.normalize(symbol)`, then call the collectors that support symbol/keyword queries with `query=canonical` (persisting with per-source failure isolation).
- **Response body**:
  ```json
  {
    "status": "ok",
    "symbol": "AAPL.US",
    "items_persisted": 5,
    "duplicates_skipped": 12,
    "reports": [
      {
        "source_id": "eodhd_news",
        "status": "ok",
        "fetched_count": 17,
        "persisted_count": 5,
        "error": null
      }
    ],
    "data_timestamp_utc": "2026-12-17T08:30:00Z"
  }
  ```
- **Security and invariant constraints**:
  - Protected by `AuthAndRateLimitMiddleware` (`REQ-FH-007`): a Bearer token is required when cloud auth is enabled, with sliding-window rate limiting against abuse.
  - All error messages are redacted of sensitive parameters (`REQ-FH-012`); `api_token` / `secret` values never leak.
  - A single collector failure is isolated from the other sources (`REQ-FH-006`).

### 2.3 Per-symbol query and scheduling
- **`GET /api/v1/market/{symbol}`**:
  - ~~Optional `refresh_news` query parameter~~ - **removed (REQ-FH-018)**: GET routes must not trigger ingestion. Per-symbol news now comes from the frontend "Fetch news for this symbol" button, which calls `POST /api/v1/intelligence/refresh` with the `symbol` and reloads the view. That endpoint is limited to 6 requests per 60 seconds per client, independent of `AUTH_ENABLED`.
  - ~~Make `EODHDNewsCollector` add the queried symbol to `related_symbols` when collecting with `query=AAPL.US`~~ - **not implemented**: it would attach the queried symbol to unrelated macro items and break existing assertions in `tests/offline/unit/test_wave1_intelligence_collectors.py`, so it was reverted. Current behavior: `related_symbols` comes only from the upstream `symbols` field, normalized and deduplicated.
- **`GET /api/v1/intelligence`**:
  - Keeps the `symbol`, `tier` and `limit` parameters, adds an optional `source_id` filter, and returns `tier_counts` (`T1_OFFICIAL` / `T2_MEDIA` / `T3_SOCIAL`) and `available_sources` for the filter bar.
- **`backend/worker/scheduler.py`**:
  - Each `run_once()` runs the market-wide `pipeline.run_once()` and then one per-symbol ingestion for each `watchlist` symbol (errors isolated; the main loop never stops).

---

## 3. Frontend design (dark financial-terminal dashboard)

### 3.1 Visual style
- **Palette** (extends the dark theme in `frontend/src/style.css`):
  - Main background: `#090e1a`
  - Sidebar and card surfaces: `#111827` / `#162033`
  - Dividers: `#243249`
  - Primary text: `#f1f5f9`; secondary text: `#94a3b8`
  - Accent: `#38bdf8` (active menu item and focus)
  - Semantic status: healthy/up `#10b981`, watch `#f59e0b`, risk/down `#ef4444`
  - Numbers and prices use `font-variant-numeric: tabular-nums` for alignment.

### 3.2 Layout (Sidebar + Topbar + Workspace + Footer)
```text
+-----------------------+------------------------------------------------------+
| FinancialHub          | [View title]       [Quick lookup AAPL.US] [Beginner/Pro]|
|-----------------------+------------------------------------------------------+
| Workspace             |                                                      |
|  * Markets            |                Main workspace (active view)          |
|  o News Hub     [61]  |                                                      |
|  o Watchlist    [3]   |                                                      |
|                       |                                                      |
|-----------------------|                                                      |
| System status         |                                                      |
|  * API online         |                                                      |
|  o LLM off (fallback) |------------------------------------------------------+
|  [Connection & Token] | Disclaimer + data UTC timestamp (REQ-FH-004, always)  |
+-----------------------+------------------------------------------------------+
```
- **No "Quant Export" sidebar entry**, and the user-facing quant export button in `ProDashboard.vue` is removed (the backend `/api/v1/quant/export` endpoint and `REQ-FH-001` remain for quant scripts and API use).
- **Responsive**: fixed 240px sidebar on desktop; below 900px it collapses into a top drawer menu.

### 3.3 Three sidebar views

#### View 1: Markets (default home)
- **Top actions**: look up any `CanonicalSymbol` (e.g. `AAPL.US`, `0700.HK`, `600519.SHG`), switch quickly between preset or watched symbols, and toggle **"Add to Watchlist / Watching"**.
- **Two view modes (`REQ-FH-010`)**:
  - Default **`Beginner View`**: plain-language summary, four health cards (`healthy / watch / caution / neutral`), Guarded AI Narrative (with the Fail-Closed deterministic facts fallback).
  - One-click **`Pro View`**: SMA-20 / RSI-14 / annualized volatility cards, Adjusted Close SVG chart, recent OHLCV table (no frontend export button).
- **Related news panel**:
  - News cards linked to the current symbol, with `T1 / T2 / T3` badges.
  - A **"Fetch news for this symbol"** button calls `POST /api/v1/intelligence/refresh` with the current `symbol` and reloads the view; if there is still no symbol-specific news, a link points to the News Hub for market-wide intelligence.

#### View 2: News Hub
- **Filter and control bar**:
  - **Credibility tier tabs**: `All` / `T1 Official` / `T2 Media` / `T3 Social` (with counts).
  - **Source filter**: `fed_press_rss`, `sina_7x24`, `eodhd_news`, `hacker_news`, `zhihu_open`.
  - **Keyword filter**: instant filtering over loaded titles, summaries and symbols.
  - **"Refresh now" button**: triggers market-wide `POST /api/v1/intelligence/refresh`, then shows a banner (for example `X new items stored, Y duplicates skipped`) and reloads the list.
- **News card stream**:
  - Each item shows its `CredibilityBadge` (T1/T2/T3), source ID, UTC publish time, title (safe `http/https` link checked by `safeHref`) and summary.
  - `related_symbols` render as clickable chips that **switch to Markets and load that symbol**.

#### View 3: Watchlist
- **Management**:
  - Persisted in `localStorage` (key `fh_watchlist_v1`), seeded on first visit with `["AAPL.US", "0700.HK", "600519.SHG"]`. (Superseded by the server-persisted Watchlist in `REQ-FH-022`.)
  - Add a `CanonicalSymbol` from the top input; remove entries one at a time.
- **Board**:
  - Card grid with each symbol's latest price, change, overall health label, related news count and short summary.
  - Clicking a card opens it in Markets.
  - A **"Refresh all symbols and news"** button fetches quotes and news sequentially / with limited concurrency to avoid backend rate limits.

#### Sidebar footer: System status & token settings
- On mount, calls `GET /api/v1/health` and shows:
  - API connection (online / offline)
  - LLM mode (enabled / off with Fail-Closed)
  - Auth mode (open locally / cloud Bearer auth)
- "Connection & Token Settings" expands a `Cloud API Token` input (kept in `sessionStorage`, never `localStorage`); any `401` response expands and highlights it automatically.

---

## 4. Changed files

### Backend
- `backend/providers/news/pipeline.py`: new shared `build_default_pipeline(db, settings)` factory.
- `backend/worker/scheduler.py`: reuses `build_default_pipeline` and adds an isolated per-`watchlist` news loop in `run_once()`.
- `backend/api/app.py`:
  - `create_app()` mounts `build_default_pipeline` by default.
  - New `POST /api/v1/intelligence/refresh`.
  - Extended `GET /api/v1/intelligence` (`source_id` filter, `tier_counts` / `available_sources`).
- `backend/providers/news/collectors.py`: reviewed how `EODHDNewsCollector` assigns `related_symbols` for `query` fetches.

### Frontend
- `frontend/src/types/api.ts`: adds `HealthResponse`, `IntelligenceListResponse`, `IntelligenceRefreshResponse`, `NavSection`.
- `frontend/src/services/apiClient.ts`: adds `fetchHealth()`, `fetchIntelligence()`, `refreshIntelligence()` (the unused `downloadQuantExport` is removed or kept as an unexposed helper).
- `frontend/src/components/SidebarNav.vue` (new): dark sidebar navigation, system status, collapsible token settings.
- `frontend/src/components/NewsHubView.vue` (new): News Hub (tier tabs, source filter, keyword search, one-click refresh, symbol chips).
- `frontend/src/components/WatchlistView.vue` (new): Watchlist (add/remove, overview cards, open details).
- `frontend/src/components/BeginnerDashboard.vue` & `ProDashboard.vue`: dark terminal styling, "Add to Watchlist" and "Fetch news for this symbol" buttons, quant export button removed from `ProDashboard`.
- `frontend/src/App.vue` & `frontend/src/style.css`: dark dashboard shell layout and shared style variables.

### Tests
- `tests/offline/unit/test_intelligence_api.py` (new): offline tests for `GET /api/v1/intelligence` filters and counts and `POST /api/v1/intelligence/refresh` (market-wide and per symbol, failure isolation, error redaction, auth protection).
- `tests/offline/unit/test_worker_scheduler.py`: adds watchlist per-symbol ingestion and error isolation cases.

---

## 5. Invariant and gate impact

| Rule / requirement | Impact |
|---|---|
| `REQ-FH-001` (As-Of, no look-ahead) | Backend `/api/v1/quant/export` is kept; removing the frontend export button does not affect it. |
| `REQ-FH-002` / `REQ-FH-003` (LLM safety, injection guard) | No change; `LLMGateway` and `UntrustedTextEnvelope` are still used. |
| `REQ-FH-004` (disclaimer and UTC timestamp) | The footer and analysis responses still always show the backend disclaimer and UTC timestamp. |
| `REQ-FH-007` (auth and rate limiting) | The new `POST /api/v1/intelligence/refresh` goes through the same middleware (401/429 protection). |
| `REQ-FH-010` (Beginner View default, Pro toggle, T1/T2/T3) | Kept and strengthened (the News Hub also always shows `T1/T2/T3` badges). |
| `REQ-FH-011..013` (spec gate, secret scan, anti-hollow tests) | New tests contain substantive assertions; verify with `python scripts/gate.py` and `npm --prefix frontend run build`. |

---

## 6. Verification plan (after implementation)
1. `python scripts/gate.py`: spec, secret scan, anti-hollow AST check and all offline pytest pass.
2. `npm --prefix frontend run build`: Vue 3 + TypeScript type check and Vite production build with zero errors.
3. Local check: start FastAPI + Vite and confirm the News Hub shows the 61 stored items, "Refresh now" works, and Markets and Watchlist interactions work end to end.
