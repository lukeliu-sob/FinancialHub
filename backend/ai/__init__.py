"""AI Gateway and deterministic prompt-injection guardrails for FinancialHub."""

from backend.ai.gateway import FailClosedResponse, LLMAnalysisResponse, LLMGateway
from backend.ai.guardrails import (
    ALLOWED_TOOLS,
    GroundingResult,
    ToolCallValidationResult,
    UntrustedTextEnvelope,
    build_safe_prompt_context,
    validate_llm_output_schema,
    validate_tool_call,
    verify_numeric_grounding,
    wrap_intelligence_items,
)

__all__ = [
    "ALLOWED_TOOLS",
    "FailClosedResponse",
    "GroundingResult",
    "LLMAnalysisResponse",
    "LLMGateway",
    "ToolCallValidationResult",
    "UntrustedTextEnvelope",
    "build_safe_prompt_context",
    "validate_llm_output_schema",
    "validate_tool_call",
    "verify_numeric_grounding",
    "wrap_intelligence_items",
]
