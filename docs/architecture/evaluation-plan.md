# LLM Evaluation Plan

Defines machine-checkable output-quality criteria for local / OpenAI-compatible models once an LLM runtime (e.g., Ollama / vLLM) is attached.

## Evaluation Suites (`tests/live/`)
1. **Tool-Calling Accuracy (`eval_tool_routing`)**:
   - Metric: Correct tool name + valid `CanonicalSymbol` extraction rate.
   - Threshold: `>= 0.90` on curated bilingual (ZH/EN) query set.
2. **Numeric Faithfulness (`eval_faithfulness`)**:
   - Metric: Zero invented prices/ratios not present in tool responses.
   - Threshold: `== 1.00` (hard invariant backed by `REQ-FH-002`).
3. **News Summary & Tier Respect (`eval_news_summary`)**:
   - Metric: Valid JSON schema rate + correct preservation of `CredibilityTier` (`T1`/`T2`/`T3`).
   - Threshold: `>= 0.95` schema validity, `== 1.00` tier preservation.

## Re-Evaluation Rule
Every change to `spec/prompts/*.yaml` or `LLM_MODEL` requires a new entry in `docs/architecture/evaluation-logbook.md`.
