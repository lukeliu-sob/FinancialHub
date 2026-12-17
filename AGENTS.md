# AGENTS.md

Rules for AI coding agents on **FinancialHub**. This file is the only authority; `.agent/rules.md` and `.opencode/rules.md` only point here. Requirements live in `spec/`, never in this file.

## System Classification
FinancialHub is a **Type C** system:
- **Type A**: AI coding agents assist development of the Python backend, Vue 3 frontend, data providers/crawlers, and quant export layer.
- **Type B**: The application itself embeds an OpenAI-compatible LLM interface (defaulting to Ollama) for natural-language queries, news summarization, and event-impact analysis.

## Minimal Disclosure: What to read, and when
Never load the entire `spec/requirements.yaml`, `docs/`, or `spec/adr/` into context by default. Use `scripts/spec_query.py` to pull only the minimal slice required for your task:

1. **Always (minimal baseline):**
   - Run `python scripts/spec_query.py --invariants` to load active `type: invariant` rules.
   - Read `spec/glossary.md` for canonical terms and code constants.
2. **Before editing a component:**
   - Run `python scripts/spec_query.py --component <path>` (or `--list-components` first if unsure) to fetch only the mapped requirement IDs, their transitive `depends_on`, and their trace-matrix verification targets.
   - Run `python scripts/spec_query.py --docs-for <path> [<path> ...]` and note the docs you must update in the same change (REQ-FH-014, `spec/doc-map.yaml`). Plan the doc edits up front, not at the end.
   - Inspect only the target module's interface contracts (e.g., `base.py`, `models.py`) and the file being modified; do not scan unrelated backend/frontend layers.
3. **Prompt work:**
   - Read only the active prompt file in `spec/prompts/` and `docs/architecture/evaluation-plan.md`. A prompt change is a requirement change.
4. **Do NOT read by default (on-demand only):**
   - `docs/` and `architecture-blueprint.md`: read a specific file **only** when the task explicitly touches that concern (e.g., `docs/architecture/misuse-cases.md` for security/guardrails, `docs/negotiation/scope-lists.md` for scope negotiation, `docs/architecture/evaluation-logbook.md` for model/prompt eval runs).
   - `spec/adr/`: read an ADR **only** when making, questioning, or superseding an architectural decision.
   - `spec/archive/`: never read unless the task is explicitly about history, audit, or a retirement guard test.

## What you may do with the spec
- Implement only entries with `status: approved` or `implemented`. **Do not implement `proposed` entries.**
- Do not build on `deprecated` entries: no new code, `depends_on`, or `test_refs` pointing at them.
- Draft new requirements only as `status: proposed`, `origin: ai-drafted`. **Never fill in `approved_by` or `approved_at`.**
- Never edit `statement` or `fit_criterion` of an approved entry; propose a new entry that supersedes it.
- Write all code, comments, UI strings, tests, specs and docs in English (REQ-FH-019). Chinese source field names or fixture data in `backend/providers/` or `tests/` need an inline `lang-exempt: <reason>` marker.
- Use glossary terms and their code constants (`spec/glossary.md`); do not invent new terms.
- Enforce invariants in deterministic Python code, never in prompts or configuration.
- Never hardcode or print secrets (such as `.env` API keys) in code, logs, tests, or responses.
- A failing test of a live requirement is a regression: **fix the code, not the test.**
- If the spec is silent or ambiguous, stop and ask. Do not guess.

## Before you finish
- Run `python scripts/gate.py` and confirm all offline checks pass, including `[docs] REQ-FH-014`.
- Every new file under `backend/` or `frontend/src/` goes into `spec/trace-matrix.csv` (preferred) or `spec/untraced-allowlist.yaml` with a real reason. Update the matrix for any component or test you move.
- Never hand-edit generated sections (README `AUTOGEN` blocks, `.env.example` keys); run `python scripts/gen_docs.py` after adding a route or an env var (REQ-FH-017).
- If a mapped doc truly needs no change, waive it explicitly: a `Docs-Impact: none - <reason>` commit trailer, or for uncommitted work the same line in the gitignored `.docs-impact` file. Never edit `spec/doc-map.yaml` just to silence the check.
- The git `commit-msg` hook (`git config core.hooksPath .githooks`) and the Claude Code Stop hook enforce this automatically.
- Answer the five change questions in your handoff / PR summary:
  1. Which spec entries changed?
  2. Which upstream/downstream artifacts are affected?
  3. Are the review gates still intact?
  4. Are new regression tests or human-review changes needed?
  5. Are all documents in sync? List the doc files you changed, or the Docs-Impact waiver reason.
