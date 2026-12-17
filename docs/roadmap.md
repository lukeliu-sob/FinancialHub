# FinancialHub Implementation Roadmap & Session Handoff

> On-demand progress tracker. Does not override `spec/requirements.yaml` (which remains the single source of truth).

## Current Status (2026-12-17)

- **GitHub Repo**: `https://github.com/lukeliu-sob/FinancialHub` (private). Governance (REQ-FH-014..017) and M3.5 work is on local branch `chore/doc-sync-gate`, not yet merged into `main` or pushed.
- **Governance Gate**: `python scripts/gate.py` passing (all 17 requirements `REQ-FH-001..017` `implemented`, 229 offline tests passing, documentation-sync and generated-docs checks included).
- **Active Work**: M3.5 implemented (`docs/architecture/dashboard-and-intelligence-refresh-plan.md`) — dark-theme sidebar Dashboard and end-to-end intelligence refresh/display verified locally.

---

## Milestone Progress

| Milestone | Scope | Mapped Requirements | Status |
|---|---|---|---|
| **Stage 0–2** | EODHD audit, Plan B governance, `spec_query.py`, `gate.py`, data source research, human spec approval | `ADR-001..004`, `REQ-FH-001..013` approved | ✅ Done |
| **M3.1** | `pyproject.toml`, `backend/core/` (`models.py`, `config.py`, `indicators.py`), Type A gate adversarial tests | `REQ-FH-011`, `REQ-FH-012`, `REQ-FH-013` (`implemented`) | ✅ Done |
| **M3.2** | Dual-mode async DB (`UTCDateTime`, `MarketFetchCoverageORM`), `ReadThroughStore`, Wave 1 Market & Intelligence providers/collectors (incl. Zhihu Open Platform), `QuantExporter` (`as_of_ts` + Parquet) | `REQ-FH-001`, `REQ-FH-005`, `REQ-FH-006`, `REQ-FH-008`, `REQ-FH-009` (`implemented`) | ✅ Done |
| **M3.3** | FastAPI REST/SSE app, deterministic disclaimer middleware, cloud auth & rate limiting, OpenAI-compatible LLM Gateway (default Ollama, Fail-Closed when `LLM_ENABLED=false`), prompt-injection guardrails + Mock LLM adversarial tests | `REQ-FH-002`, `REQ-FH-003`, `REQ-FH-004`, `REQ-FH-007` (`implemented`) | ✅ Done |
| **M3.4** | Vue 3 + TypeScript + Vite frontend (`UIMode.BEGINNER` default + `UIMode.PRO` toggle, `T1`/`T2`/`T3` credibility badges), resident `backend/worker/` scheduler, `Dockerfile` + `docker-compose.yml` | `REQ-FH-010` (`implemented`) | ✅ Done |
| **M3.5** | Dark-theme sidebar Dashboard (`金融产品查询` / `新闻汇总` / `我的关注`), remove frontend quant export button, wire `POST /api/v1/intelligence/refresh` & per-symbol news ingestion (`docs/architecture/dashboard-and-intelligence-refresh-plan.md`) | `REQ-FH-015`, `REQ-FH-016` (`implemented`); builds on `REQ-FH-006`, `REQ-FH-009`, `REQ-FH-010` | ✅ Done |
| **Gov-1** | Documentation sync enforcement: bidirectional trace coverage + `spec/doc-map.yaml` doc-impact check, commit-msg & Claude Code Stop hooks, generated README endpoint table and `.env.example` keys (`scripts/gen_docs.py`) | `REQ-FH-014`, `REQ-FH-017` (`implemented`) | ✅ Done |
| **Stage 4** | Cloud VPS Docker Compose deployment, attach local/private LLM, run `tests/live/` evaluation suites & log to `docs/architecture/evaluation-logbook.md` | — | ⬜ Pending |

---

## Quick Resume Guide for New Session
1. Load minimal baseline via `AGENTS.md`:
   ```bash
   python scripts/spec_query.py --invariants
   ```
2. Enable git hooks once per clone: `git config core.hooksPath .githooks`.
3. Merge `chore/doc-sync-gate` into `main`, then proceed to Stage 4 live evaluation and deployment.
4. Open follow-up before cloud deploy: `GET /api/v1/market/{symbol}?refresh_news=true` triggers outbound collection from a GET and is not covered by any requirement; it is rate-limited only when `AUTH_ENABLED=true`.
