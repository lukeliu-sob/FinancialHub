# FinancialHub Implementation Roadmap & Session Handoff

> On-demand progress tracker. Does not override `spec/requirements.yaml` (which remains the single source of truth).

## Current Status (2026-12-21)

- **GitHub Repo**: `https://github.com/lukeliu-sob/FinancialHub` (private). Governance (REQ-FH-014..018) and M3.5 work merged into `main` via PR #1 (`a216080`).
- **Governance Gate**: `python scripts/gate.py` passing (`REQ-FH-001..022` and `REQ-FH-024` `implemented`, `REQ-FH-023` deprecated, offline tests passing, English-only, documentation-sync and generated-docs checks included).
- **Active Work**: M4.0-M4.2 implemented and merged into `main` (`637bc8b`); intelligence source fixes merged (`8fce850`); catalog now covers NASDAQ, HKEX, SSE and SZSE (about 15,300 instruments). Focus Item threshold lowered to 0.05 (`REQ-FH-024`, plan section 9). M4.3 (REQ-FH-025..027) merged into `main` (`2396e4b`, 2026-12-18): EODHD INDX indices in the catalog, Nasdaq-100 main continuous futures `NQ.CME` from AKShare (routed by exchange suffix), and INDEX/FUTURE Beginner cards with a CME roll calendar. Run `python -m backend.worker.catalog_sync` once to load INDX and CME. M5 frontend clean-up (REQ-FH-028..030, REQ-FH-033 superseding 031) merged into `main` (`64d5a34`); draft REQ-FH-032 (product descriptions) suspended and withdrawn. M6 search results page (REQ-FH-034 superseding 021, REQ-FH-035) merged into `main` (`841f1d4`). M7 News Hub work (REQ-FH-036..040) merged into `main` (`992c7c8`): Watchlist-only quick picks, source include/exclude, seven more RSS sources, worker-only full article text (new dependency `trafilatura`; new table `intelligence_article_texts` created by `init_db`). M8 News Hub source display (REQ-FH-041) implemented on branch `feat/m8-news-source-display`: the Sources filter is one dropdown with checkboxes, and sources show reader-facing names (for example CNBC). Next: Stage 4.
- **Zhihu source (2026-12-17)**: `zhihu_open` now calls the Zhihu Open Platform HTTP API directly (Bearer Access Secret + `X-Request-Timestamp`) instead of the CLI, so it also runs in the Linux containers. The old wiring never passed a CLI path and parsed a guessed response shape, so it always failed or returned nothing. Quota guards: hot list at most once per 30 min per process (100/day quota), Zhihu search capped at 2,000 calls per UTC day per process (5,000/day quota).
- **Intelligence refresh (2026-12-17)**: sources are now fetched concurrently (`asyncio.gather`) and persisted once in collector order, so a refresh takes as long as the slowest source instead of the sum. RSS feeds are requested with a `FinancialHub/0.1 (RSS reader)` User-Agent because CNBC answers 403 to the default `python-httpx` agent.

---

## Milestone Progress

| Milestone | Scope | Mapped Requirements | Status |
|---|---|---|---|
| **Stage 0–2** | EODHD audit, Plan B governance, `spec_query.py`, `gate.py`, data source research, human spec approval | `ADR-001..004`, `REQ-FH-001..013` approved | ✅ Done |
| **M3.1** | `pyproject.toml`, `backend/core/` (`models.py`, `config.py`, `indicators.py`), Type A gate adversarial tests | `REQ-FH-011`, `REQ-FH-012`, `REQ-FH-013` (`implemented`) | ✅ Done |
| **M3.2** | Dual-mode async DB (`UTCDateTime`, `MarketFetchCoverageORM`), `ReadThroughStore`, Wave 1 Market & Intelligence providers/collectors (incl. Zhihu Open Platform), `QuantExporter` (`as_of_ts` + Parquet) | `REQ-FH-001`, `REQ-FH-005`, `REQ-FH-006`, `REQ-FH-008`, `REQ-FH-009` (`implemented`) | ✅ Done |
| **M3.3** | FastAPI REST/SSE app, deterministic disclaimer middleware, cloud auth & rate limiting, OpenAI-compatible LLM Gateway (default Ollama, Fail-Closed when `LLM_ENABLED=false`), prompt-injection guardrails + Mock LLM adversarial tests | `REQ-FH-002`, `REQ-FH-003`, `REQ-FH-004`, `REQ-FH-007` (`implemented`) | ✅ Done |
| **M3.4** | Vue 3 + TypeScript + Vite frontend (`UIMode.BEGINNER` default + `UIMode.PRO` toggle, `T1`/`T2`/`T3` credibility badges), resident `backend/worker/` scheduler, `Dockerfile` + `docker-compose.yml` | `REQ-FH-010` (`implemented`) | ✅ Done |
| **M3.5** | Dark-theme sidebar Dashboard (Markets / News Hub / Watchlist), remove frontend quant export button, wire `POST /api/v1/intelligence/refresh` & per-symbol news ingestion (`docs/architecture/dashboard-and-intelligence-refresh-plan.md`) | `REQ-FH-015`, `REQ-FH-016`, `REQ-FH-018` (`implemented`); builds on `REQ-FH-006`, `REQ-FH-009`, `REQ-FH-010` | ✅ Done |
| **Gov-1** | Documentation sync enforcement: bidirectional trace coverage + `spec/doc-map.yaml` doc-impact check, commit-msg & Claude Code Stop hooks, generated README endpoint table and `.env.example` keys (`scripts/gen_docs.py`) | `REQ-FH-014`, `REQ-FH-017` (`implemented`) | ✅ Done |
| **M4.0** | English-only repository: gate `[lang]` check, translate UI strings and docs | `REQ-FH-019` (`implemented`) | ✅ Done |
| **M4.1** | Instrument Catalog (NASDAQ, then HKEX, SSE, SZSE), instrument search bar, server-persisted Watchlist (`docs/architecture/m4-instrument-search-and-focus-plan.md`) | `REQ-FH-020`, `REQ-FH-021`, `REQ-FH-022` (`implemented`) | ✅ Done |
| **M4.2** | "You may want to focus on" Focus Items in the Watchlist view (TF-IDF similarity + SimHash dedup, no LLM) | `REQ-FH-024` (`implemented`, threshold 0.05; supersedes deprecated `REQ-FH-023`) | ✅ Done |
| **M4.3** | Asset classes: NASDAQ indices, Nasdaq-100 main continuous futures, per-class Beginner cards (plan section 6) | `REQ-FH-025`, `REQ-FH-026`, `REQ-FH-027` (`implemented`) | ✅ Done (merged `2396e4b`) |
| **M5** | Frontend clean-up: remove redundant copy, paginated NewsFeedList (5-10 per page), Watchlist products first with 5 rotating Focus Items, readable Pro price chart with axes and tooltip (`docs/architecture/m5-frontend-ux-plan.md`) | `REQ-FH-028`..`REQ-FH-031` (`implemented`); product profile on cards (draft REQ-FH-032) suspended and withdrawn; `REQ-FH-033` chart duration selector (`implemented`, supersedes `REQ-FH-031`) | ✅ Done (merged `64d5a34`) |
| **M6** | Search results page with filters and paging; Search button on the topbar box (`docs/architecture/m6-search-page-plan.md`) | `REQ-FH-034` (supersedes `REQ-FH-021`), `REQ-FH-035` (`implemented`) | ✅ Done (merged `841f1d4`) |
| **M7** | Quick picks show only Watchlist products; News Hub source include/exclude; seven more RSS sources (ECB, BIS, MarketWatch, WSJ, FT, InvestingLive, SCMP); worker-only full article text for T1/T2 sources (`docs/architecture/m7-news-hub-plan.md`) | `REQ-FH-036`..`REQ-FH-040` (`implemented`) | ✅ Done (merged `992c7c8`) |
| **M8** | News Hub Sources filter as one dropdown with checkboxes; human-readable source display names on checkboxes and news source pills | `REQ-FH-041` (`implemented`, extends `REQ-FH-038`) | ✅ Done (branch `feat/m8-news-source-display`) |
| **Stage 4** | Cloud VPS Docker Compose deployment, attach local/private LLM, run `tests/live/` evaluation suites & log to `docs/architecture/evaluation-logbook.md` | — | ⬜ Pending |

---

## Quick Resume Guide for New Session
1. Load minimal baseline via `AGENTS.md`:
   ```bash
   python scripts/spec_query.py --invariants
   ```
2. Enable git hooks once per clone: `git config core.hooksPath .githooks`.
3. Proceed to Stage 4 live evaluation and deployment.
4. CI (`.github/workflows/governance-gate.yml`) runs the governance gate and frontend build on every PR and push to `main`.
