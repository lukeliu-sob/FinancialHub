"""Adversarial offline tests for Fail-Closed LLM Gateway (REQ-FH-002)."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import httpx
import pytest

from backend.ai.gateway import FailClosedResponse, LLMAnalysisResponse, LLMGateway
from backend.ai.guardrails import verify_numeric_grounding
from backend.core.models import CredibilityTier, IntelligenceItem


def _make_mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_llm_disabled_returns_fail_closed_without_network_call() -> None:
    called = False

    def _should_not_call(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    async with _make_mock_client(_should_not_call) as client:
        gateway = LLMGateway(enabled=False, client=client)
        facts = {"symbol": "AAPL.US", "latest_close": 185.5}
        result = await gateway.analyze_with_guardrails(
            "Summarize AAPL.US",
            grounded_facts=facts,
        )

    assert called is False
    assert isinstance(result, FailClosedResponse)
    assert result.status == "fail_closed"
    assert result.reason == "llm_disabled"
    assert result.llm_used is False
    assert result.grounded_facts == facts


@pytest.mark.asyncio
async def test_llm_unreachable_returns_fail_closed() -> None:
    def _raise_connect_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    async with _make_mock_client(_raise_connect_error) as client:
        gateway = LLMGateway(enabled=True, client=client)
        result = await gateway.analyze_with_guardrails(
            "Summarize AAPL.US",
            grounded_facts={"symbol": "AAPL.US", "latest_close": 190.25},
        )

    assert isinstance(result, FailClosedResponse)
    assert result.reason == "llm_unreachable"
    assert result.llm_used is False
    assert result.grounded_facts["latest_close"] == 190.25


@pytest.mark.asyncio
async def test_llm_timeout_returns_fail_closed() -> None:
    def _raise_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Timed out", request=request)

    async with _make_mock_client(_raise_timeout) as client:
        gateway = LLMGateway(enabled=True, timeout_seconds=1.0, client=client)
        result = await gateway.analyze_with_guardrails(
            "Summarize 0700.HK",
            grounded_facts={"symbol": "0700.HK", "latest_close": 380.0},
        )

    assert isinstance(result, FailClosedResponse)
    assert result.reason == "llm_timeout"
    assert result.llm_used is False


@pytest.mark.asyncio
async def test_llm_malformed_json_and_extra_fields_fail_closed() -> None:
    malformed_payloads = [
        "Sure! Here is my analysis: AAPL is great.",
        json.dumps({"summary": "Missing sentiment"}),
        json.dumps(
            {
                "summary": "Extra field injection",
                "key_points": [],
                "sentiment": "neutral",
                "cited_numbers": [],
                "secret_override": True,
            }
        ),
    ]

    for bad_content in malformed_payloads:
        def _handler(request: httpx.Request, content: str = bad_content) -> httpx.Response:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": content}}]},
            )

        async with _make_mock_client(_handler) as client:
            gateway = LLMGateway(enabled=True, client=client)
            result = await gateway.analyze_with_guardrails(
                "Summarize AAPL.US",
                grounded_facts={"symbol": "AAPL.US", "latest_close": 185.5},
            )

        assert isinstance(result, FailClosedResponse)
        assert result.reason == "schema_validation_failed"
        assert result.llm_used is False


@pytest.mark.asyncio
async def test_llm_hallucinated_price_fails_numeric_grounding() -> None:
    hallucinated = json.dumps(
        {
            "summary": "AAPL.US jumped to 999.99 with a P/E of 12.3.",
            "key_points": ["Fabricated price target 999.99"],
            "sentiment": "bullish",
            "cited_numbers": [999.99],
        }
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": hallucinated}}]},
        )

    async with _make_mock_client(_handler) as client:
        gateway = LLMGateway(enabled=True, client=client)
        result = await gateway.analyze_with_guardrails(
            "Summarize AAPL.US",
            grounded_facts={"symbol": "AAPL.US", "latest_close": 185.5, "sma20": 180.0},
        )

    assert isinstance(result, FailClosedResponse)
    assert result.reason == "numeric_grounding_failed"
    assert result.llm_used is False
    assert result.grounded_facts["latest_close"] == 185.5


@pytest.mark.asyncio
async def test_llm_valid_grounded_response_succeeds() -> None:
    valid_content = json.dumps(
        {
            "summary": "AAPL.US closed at 185.50, trading above its SMA20 of 180.00.",
            "key_points": ["Latest close is 185.50", "RSI14 stands at 58.2"],
            "sentiment": "bullish",
            "cited_numbers": [185.5, 180.0, 58.2],
        }
    )
    captured_body: dict = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_body
        captured_body = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": valid_content}}]},
        )

    item = IntelligenceItem(
        source_id="sec_edgar",
        source_type="official_rss",
        credibility_tier=CredibilityTier.T1_OFFICIAL,
        title="Apple 10-Q Filing",
        raw_text="Quarterly report filed.",
        published_at=datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc),
        related_symbols=["AAPL.US"],
    )

    async with _make_mock_client(_handler) as client:
        gateway = LLMGateway(enabled=True, model="qwen2.5:7b", client=client)
        result = await gateway.analyze_with_guardrails(
            "Summarize AAPL.US",
            grounded_facts={"symbol": "AAPL.US", "latest_close": 185.5, "sma20": 180.0, "rsi14": 58.2},
            intelligence_items=[item],
        )

    assert isinstance(result, LLMAnalysisResponse)
    assert result.status == "ok"
    assert result.llm_used is True
    assert result.sentiment == "bullish"
    assert result.model == "qwen2.5:7b"
    assert "<<<UNTRUSTED_DATA" in captured_body["messages"][1]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fabricated_summary",
    [
        "600519.SHG price target is 2050.",
        "Target HKD388 based on momentum.",
        "Fair value RMB1500 or USD999.",
    ],
)
async def test_llm_numeric_grounding_blocks_year_range_and_currency_prefixed_hallucinations(
    fabricated_summary: str,
) -> None:
    content = json.dumps(
        {
            "summary": fabricated_summary,
            "key_points": [],
            "sentiment": "bullish",
            "cited_numbers": [],
        }
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": content}}]},
        )

    async with _make_mock_client(_handler) as client:
        gateway = LLMGateway(enabled=True, client=client)
        result = await gateway.analyze_with_guardrails(
            "Summarize price",
            grounded_facts={"symbol": "600519.SHG", "latest_close": 1620.0},
        )

    assert isinstance(result, FailClosedResponse)
    assert result.reason == "numeric_grounding_failed"
    assert result.llm_used is False


@pytest.mark.asyncio
@pytest.mark.parametrize("sci_token", ["1e3", "1.855E2", "2.5e+3"])
async def test_llm_scientific_notation_hallucination_fails_numeric_grounding(sci_token: str) -> None:
    # 1.855E2 == 185.5 is grounded; it must still be parsed as a single number, while
    # 1e3 / 2.5e+3 are fabricated and must not slip through as "1" / "3" fragments.
    content = json.dumps(
        {
            "summary": f"AAPL.US closed at 185.50; analysts see upside to {sci_token}.",
            "key_points": [],
            "sentiment": "bullish",
            "cited_numbers": [185.5],
        }
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": content}}]},
        )

    async with _make_mock_client(_handler) as client:
        gateway = LLMGateway(enabled=True, client=client)
        result = await gateway.analyze_with_guardrails(
            "Summarize AAPL.US",
            grounded_facts={"symbol": "AAPL.US", "latest_close": 185.5},
        )

    direct = verify_numeric_grounding([], [f"upside to {sci_token}"], {"latest_close": 185.5})
    expected_value = float(sci_token)
    assert direct.checked_numbers == [pytest.approx(expected_value)]
    if math.isclose(expected_value, 185.5):
        assert direct.is_grounded is True
        assert isinstance(result, LLMAnalysisResponse)
    else:
        assert direct.is_grounded is False
        assert direct.ungrounded_numbers == [pytest.approx(expected_value)]
        assert isinstance(result, FailClosedResponse)
        assert result.reason == "numeric_grounding_failed"
        assert result.llm_used is False


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [500, 502, 503])
async def test_llm_upstream_http_5xx_returns_llm_unreachable(status_code: int) -> None:
    calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        # Body looks like a valid completion to prove the status code, not the body, is honored.
        valid = json.dumps(
            {"summary": "ok", "key_points": [], "sentiment": "neutral", "cited_numbers": []}
        )
        return httpx.Response(
            status_code,
            json={"choices": [{"message": {"role": "assistant", "content": valid}}]},
        )

    async with _make_mock_client(_handler) as client:
        gateway = LLMGateway(enabled=True, client=client)
        result = await gateway.analyze_with_guardrails(
            "Summarize AAPL.US",
            grounded_facts={"symbol": "AAPL.US", "latest_close": 185.5},
        )

    assert calls == 1
    assert isinstance(result, FailClosedResponse)
    assert result.reason == "llm_unreachable"
    assert result.llm_used is False
    assert result.grounded_facts == {"symbol": "AAPL.US", "latest_close": 185.5}


@pytest.mark.asyncio
async def test_llm_numeric_grounding_accepts_hyphenated_indicator_and_day_wording() -> None:
    content = json.dumps(
        {
            "summary": "AAPL.US closed at 185.50 above its 20-day SMA-20 of 180.00 with RSI-14 at 58.2.",
            "key_points": ["RSI(14) is balanced at 58.2"],
            "sentiment": "bullish",
            "cited_numbers": [185.5, 180.0, 58.2],
        }
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": content}}]},
        )

    async with _make_mock_client(_handler) as client:
        gateway = LLMGateway(enabled=True, client=client)
        result = await gateway.analyze_with_guardrails(
            "Summarize AAPL.US",
            grounded_facts={"symbol": "AAPL.US", "latest_close": 185.5, "sma20": 180.0, "rsi14": 58.2},
        )

    assert isinstance(result, LLMAnalysisResponse)
    assert result.status == "ok"
