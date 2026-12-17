# FinancialHub Implementation Roadmap & Session Handoff

> On-demand progress tracker. Does not override `spec/requirements.yaml` (which remains the single source of truth).

## Current Status (2026-12-17)

- **GitHub Repo**: `https://github.com/lukeliu-sob/FinancialHub` (private; v1 governance baseline pushed at `3fc4a36`).
- **Governance Gate**: `python scripts/gate.py` passing (`89/89` offline tests, `REQ-FH-011/012/013` static & AST checks OK).
- **Working Tree Note**: M3.1 + M3.2 implementation and 89 offline tests are verified locally and ready to be committed & pushed to `origin/main`.

---

## Milestone Progress

| Milestone | Scope | Mapped Requirements | Status |
|---|---|---|---|
| **Stage 0–2** | EODHD audit, Plan B governance, `spec_query.py`, `gate.py`, data source research, human spec approval | `ADR-001..004`, `REQ-FH-001..013` approved | ✅ Done |
| **M3.1** | `pyproject.toml`, `backend/core/` (`models.py`, `config.py`, `indicators.py`), Type A gate adversarial tests | `REQ-FH-011`, `REQ-FH-012`, `REQ-FH-013` (`implemented`) | ✅ Done |
| **M3.2** | Dual-mode async DB (`UTCDateTime`, `MarketFetchCoverageORM`), `ReadThroughStore`, Wave 1 Market & Intelligence providers/collectors (incl. Zhihu Open Platform), `QuantExporter` (`as_of_ts` + Parquet) | `REQ-FH-001`, `REQ-FH-005`, `REQ-FH-006`, `REQ-FH-008`, `REQ-FH-009` (`implemented`) | ✅ Done |
| **M3.3 (Next)** | FastAPI REST/SSE app, deterministic disclaimer middleware, cloud auth & rate limiting, OpenAI-compatible LLM Gateway (default Ollama, Fail-Closed when `LLM_ENABLED=false`), prompt-injection guardrails + Mock LLM adversarial tests | `REQ-FH-002`, `REQ-FH-003`, `REQ-FH-004`, `REQ-FH-007` (`approved`) | ⏳ Next |
| **M3.4** | Vue 3 + TypeScript + Vite frontend (`UIMode.BEGINNER` default + `UIMode.PRO` toggle, `T1`/`T2`/`T3` credibility badges), resident `backend/worker/` scheduler, `Dockerfile` + `docker-compose.yml` | `REQ-FH-010` (`approved`) | ⬜ Pending |
| **Stage 4** | Cloud VPS Docker Compose deployment, attach local/private LLM, run `tests/live/` evaluation suites & log to `docs/architecture/evaluation-logbook.md` | — | ⬜ Pending |

---

## Quick Resume Guide for New Session
1. Load minimal baseline via `AGENTS.md`:
   ```bash
   python scripts/spec_query.py --invariants
   python scripts/spec_query.py --component backend/ai/gateway.py
   python scripts/spec_query.py --component backend/api/
   ```
2. Commit & push M3.1 + M3.2 if not yet committed (`git status --short` — confirm `.env` stays ignored).
3. Implement **M3.3** (`backend/ai/gateway.py`, `backend/ai/guardrails.py`, `backend/api/middleware.py`, `backend/api/auth.py`, `backend/api/app.py`, `backend/api/view_models.py`), then dispatch independent `adversarial-qa` subagents to review & write offline tests before running `python scripts/gate.py`.
4. Note: `local-opus-reviewer` (`review_with_opus`) timed out on this machine in the previous session; use `adversarial-qa` subagents (or verify `local-opus` CLI separately) to avoid >1 min stalls.
