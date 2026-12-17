# Invariant Enforcement Map

Every `type: invariant` entry in `spec/requirements.yaml` must be enforced in deterministic Python code, never solely in prompts or configuration.

## Type A — Development-Time Invariants (AI Coding Agent Governance)

| Req ID | Invariant Summary | Deterministic Enforcement Point | Verification |
|---|---|---|---|
| `REQ-FH-011` | No self-approval by AI, no approval fields on `proposed`, no `deprecated`/`retired` dependencies | `scripts/gate.py` (`validate_spec`) | `tests/offline/adversarial/test_gate_spec_authority.py` |
| `REQ-FH-012` | Zero hardcoded secrets / `.env` value leaks in repo + `.env` excluded in `.gitignore` | `scripts/gate.py` (`scan_secrets`) | `tests/offline/adversarial/test_gate_secret_scan.py` |
| `REQ-FH-013` | Every `implemented` REQ has existing component & non-hollow tests (AST assertion check) | `scripts/gate.py` (`validate_implemented_and_tests`) | `tests/offline/adversarial/test_gate_anti_hollow_tests.py` |
| `REQ-FH-014` | Every backend/frontend source file is traced or allowlisted with a reason; code changes matched by `spec/doc-map.yaml` ship with a mapped doc change or a `Docs-Impact: none - <reason>` waiver | `scripts/gate.py` (`validate_doc_sync`), run by `.githooks/commit-msg` and the Claude Code Stop hook in `.claude/settings.json` | `tests/offline/adversarial/test_gate_doc_sync.py` |
| `REQ-FH-017` | README endpoint table equals `create_app()` routes; `.env.example` keys equal env vars read in `backend/` plus `env_compose_only` in `spec/doc-map.yaml` | `scripts/gen_docs.py` (`check_generated_docs`), called by `scripts/gate.py` (`validate_generated_docs`) | `tests/offline/adversarial/test_gate_generated_docs.py` |
| `REQ-FH-019` | Repository text is English: no CJK characters in tracked files outside `spec/archive/`, except lines in `backend/providers/` or `tests/` carrying a `lang-exempt: <reason>` marker | `scripts/gate.py` (`scan_language`) | `tests/offline/adversarial/test_gate_language.py` |

Enforcement points for Type A checks: local `python scripts/gate.py`, the git `commit-msg` hook (`.githooks/`), the Claude Code Stop hook (`.claude/settings.json`), and CI (`.github/workflows/governance-gate.yml`, runs `gate.py --base` on pull requests and pushes to `main`).

## Type B — Runtime Invariants (System & Embedded LLM Governance)

| Req ID | Invariant Summary | Deterministic Enforcement Point | Verification |
|---|---|---|---|
| `REQ-FH-001` | Zero look-ahead bias in quant exports (`<= as_of_ts`) | `backend/quant/exporter.py` SQL `WHERE` predicate + post-query assertion | `tests/offline/boundary/test_as_of_cutoff.py` (`-1s`, `0s`, `+1s`) |
| `REQ-FH-002` | Fail-Closed when LLM disabled, unreachable, or invalid output | `backend/ai/gateway.py` + Pydantic response validator returning `FailClosedResponse` | `tests/offline/adversarial/test_llm_fail_closed.py` |
| `REQ-FH-003` | Untrusted text isolation + tool whitelist against prompt injection | `backend/ai/guardrails.py` (`UntrustedTextEnvelope` + strict tool allowlist) | `tests/offline/adversarial/test_prompt_injection_guard.py` |
| `REQ-FH-004` | Mandatory disclaimer & UTC timestamp on analysis/forecast responses | `backend/api/middleware.py` deterministic response envelope | `tests/offline/unit/test_disclaimer_middleware.py` |
