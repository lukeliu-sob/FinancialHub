# ADR-002: OpenAI-Compatible Local LLM Gateway with Fail-Closed Degradation

- **Status:** Accepted
- **Date:** 2026-12-17
- **Deciders:** project-owner

## Context
Future enterprise migration prohibits sending sensitive financial analysis to closed-source external LLM APIs, so the system must target locally/privately deployable LLMs. However, the developer currently has no local GPU hardware to run an LLM during initial development.

## Decision
1. **Protocol**: All LLM interactions use the **OpenAI-compatible Chat Completions / Tool Calling HTTP protocol** (`backend/ai/gateway.py`).
2. **Default Target**: Default configuration in `.env.example` targets **Ollama** (`LLM_BASE_URL=http://localhost:11434/v1`), switchable via environment variables to vLLM, llama.cpp server, or any OpenAI-compatible endpoint without code changes.
3. **Fail-Closed Decoupling**:
   - `LLM_ENABLED=false` by default until a model server is attached.
   - All deterministic features (market queries, charts, news aggregation, quant export) operate independently of the LLM.
   - Offline tests use a deterministic Mock OpenAI-compatible adapter so CI and local gates never require a live GPU.

## Consequences
- Full development and verification can proceed immediately without local GPU hardware.
- Switching to a private Ollama/vLLM server later requires only `.env` configuration and running `tests/live/` evaluation suites.
