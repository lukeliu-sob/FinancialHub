# Versioned Runtime Prompts

Every runtime prompt used by `backend/ai/` must be stored here as a versioned YAML file (e.g., `nl_query_v1.0.yaml`, `news_summary_v1.0.yaml`).

Rules:
- A prompt change is a requirement change: review, test against `docs/architecture/evaluation-plan.md`, log results in `docs/architecture/evaluation-logbook.md`, and obtain human approval.
- Never place hard safety invariants solely in prompts; enforce them in deterministic Python code (`backend/ai/guardrails.py`).
