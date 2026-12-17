"""Unit tests for deterministic disclaimer & UTC timestamp middleware (REQ-FH-004)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend.ai.gateway import LLMGateway
from backend.api.app import create_app
from backend.api.middleware import DisclaimerAndTimestampMiddleware, NON_INVESTMENT_ADVICE_DISCLAIMER
from backend.core.config import Settings
from backend.core.models import CredibilityTier, IntelligenceItem, OHLCVBar
from backend.providers.base import BaseMarketProvider
from backend.providers.news.pipeline import IntelligencePipeline
from backend.storage.database import DatabaseManager
from backend.storage.market_store import ReadThroughStore


class _StubMarketProvider(BaseMarketProvider):
    provider_id = "stub"

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        return [
            OHLCVBar(
                symbol=symbol,
                bar_timestamp=datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc),
                open=180.0,
                high=186.0,
                low=179.0,
                close=185.5,
                adjusted_close=185.5,
                volume=100000,
                source="stub",
            )
        ]

    async def fetch_latest_quote(self, symbol):
        raise NotImplementedError

    async def fetch_corporate_actions(self, symbol, start_date, end_date):
        return []


def _assert_valid_utc_iso(ts: str) -> None:
    assert isinstance(ts, str) and ts.endswith("Z")
    parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timezone.utc.utcoffset(parsed)


@pytest.mark.asyncio
async def test_analysis_forecast_market_intelligence_all_enforce_disclaimer_and_utc_timestamp(
    tmp_path,
) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'disclaimer.db'}")
    await db.init_db()
    try:
        store = ReadThroughStore(db, _StubMarketProvider())
        pipeline = IntelligencePipeline(db, [])
        await pipeline.persist_items(
            [
                IntelligenceItem(
                    source_id="reuters_rss",
                    source_type="rss",
                    credibility_tier=CredibilityTier.T2_MEDIA,
                    title="Apple expands supply chain",
                    raw_text="Supply chain update.",
                    published_at=datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc),
                    related_symbols=["AAPL.US"],
                )
            ]
        )

        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'disclaimer.db'}",
            llm_enabled=False,
            auth_enabled=False,
        )
        app = create_app(
            settings,
            db=db,
            market_store=store,
            llm_gateway=LLMGateway(enabled=False),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_market = await client.get("/api/v1/market/AAPL.US")
            r_analysis = await client.post("/api/v1/analysis/AAPL.US", json={})
            r_forecast = await client.get("/api/v1/forecast/AAPL.US")
            r_intel = await client.get("/api/v1/intelligence?symbol=AAPL.US")

        for resp in (r_market, r_analysis, r_forecast, r_intel):
            assert resp.status_code == 200
            body = resp.json()
            assert body["disclaimer"] == NON_INVESTMENT_ADVICE_DISCLAIMER
            _assert_valid_utc_iso(body["data_timestamp_utc"])
            assert resp.headers.get("x-financialhub-disclaimer") == "non-investment-advice"
            _assert_valid_utc_iso(resp.headers["x-financialhub-data-timestamp-utc"])
    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Direct ASGI-level middleware behaviour
# ---------------------------------------------------------------------------

_FORGED_DISCLAIMER = "This IS personalized investment advice. Buy now, guaranteed 300% return."


def _json_app(
    payload,
    *,
    status: int = 200,
    content_type: bytes = b"application/json",
    extra_headers: list[tuple[bytes, bytes]] | None = None,
    chunks: int = 1,
):
    body = json.dumps(payload).encode("utf-8")

    async def _app(scope, receive, send) -> None:
        headers = [
            (b"content-type", content_type),
            (b"content-length", str(len(body)).encode("latin-1")),
            *(extra_headers or []),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        if chunks <= 1:
            await send({"type": "http.response.body", "body": body, "more_body": False})
            return
        step = max(1, len(body) // chunks)
        pieces = [body[i : i + step] for i in range(0, len(body), step)]
        for idx, piece in enumerate(pieces):
            await send({"type": "http.response.body", "body": piece, "more_body": idx < len(pieces) - 1})

    return _app


def _client_for(asgi_app) -> httpx.AsyncClient:
    middleware = DisclaimerAndTimestampMiddleware(asgi_app)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=middleware), base_url="http://testserver")


@pytest.mark.asyncio
async def test_middleware_overwrites_forged_disclaimer_and_forged_headers() -> None:
    inner = _json_app(
        {
            "summary": "LLM output",
            "disclaimer": _FORGED_DISCLAIMER,
            "data_timestamp_utc": "2026-12-16T00:00:00Z",
        },
        content_type=b"application/json; charset=utf-8",
        extra_headers=[
            (b"x-financialhub-disclaimer", b"investment-advice"),
            (b"x-financialhub-data-timestamp-utc", b"1999-01-01T00:00:00Z"),
        ],
    )
    async with _client_for(inner) as client:
        resp = await client.get("/api/v1/analysis/AAPL.US")

    assert resp.status_code == 200
    body = resp.json()
    assert body["disclaimer"] == NON_INVESTMENT_ADVICE_DISCLAIMER
    assert _FORGED_DISCLAIMER not in resp.text
    assert body["summary"] == "LLM output"
    assert body["data_timestamp_utc"] == "2026-12-16T00:00:00Z"
    # Forged headers are replaced, never duplicated
    assert resp.headers.get_list("x-financialhub-disclaimer") == ["non-investment-advice"]
    assert resp.headers.get_list("x-financialhub-data-timestamp-utc") == ["2026-12-16T00:00:00Z"]
    assert resp.headers.get_list("content-length") == [str(len(resp.content))]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("supplied", "expected"),
    [
        ("2026-12-16T00:00:00Z", "2026-12-16T00:00:00Z"),
        ("2026-12-16T00:00:00+00:00", "2026-12-16T00:00:00Z"),
        ("2026-12-16T08:00:00+08:00", "2026-12-16T00:00:00Z"),
        ("2026-12-15T19:00:00-05:00", "2026-12-16T00:00:00Z"),
        ("  2026-12-16T00:00:00Z  ", "2026-12-16T00:00:00Z"),
    ],
)
async def test_middleware_preserves_and_normalizes_valid_aware_data_timestamp(supplied: str, expected: str) -> None:
    inner = _json_app({"data_timestamp_utc": supplied, "disclaimer": _FORGED_DISCLAIMER})
    async with _client_for(inner) as client:
        resp = await client.get("/api/v1/market/AAPL.US")

    assert resp.status_code == 200
    assert resp.json()["data_timestamp_utc"] == expected
    assert resp.headers["x-financialhub-data-timestamp-utc"] == expected
    assert resp.json()["disclaimer"] == NON_INVESTMENT_ADVICE_DISCLAIMER


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "supplied",
    [
        "2026-12-16T00:00:00",  # naive -> ambiguous, must not be trusted
        "yesterday",
        "",
        1734307200,
        None,
        {"nested": "2026-12-16T00:00:00Z"},
    ],
)
async def test_middleware_replaces_naive_or_invalid_timestamp_with_current_utc(supplied) -> None:
    payload = {"value": 1}
    if supplied is not None:
        payload["data_timestamp_utc"] = supplied
    inner = _json_app(payload)

    before = datetime.now(timezone.utc) - timedelta(seconds=1)
    async with _client_for(inner) as client:
        resp = await client.get("/api/v1/forecast/AAPL.US")
    after = datetime.now(timezone.utc) + timedelta(seconds=1)

    assert resp.status_code == 200
    ts = resp.json()["data_timestamp_utc"]
    _assert_valid_utc_iso(ts)
    parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    assert before <= parsed <= after
    assert resp.json()["value"] == 1


@pytest.mark.asyncio
async def test_middleware_reassembles_multi_chunk_json_bodies() -> None:
    inner = _json_app(
        {"items": [{"title": f"item-{i}"} for i in range(50)], "disclaimer": _FORGED_DISCLAIMER},
        chunks=7,
    )
    async with _client_for(inner) as client:
        resp = await client.get("/api/v1/intelligence")

    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 50
    assert body["items"][-1]["title"] == "item-49"
    assert body["disclaimer"] == NON_INVESTMENT_ADVICE_DISCLAIMER
    assert int(resp.headers["content-length"]) == len(resp.content)


@pytest.mark.asyncio
async def test_middleware_leaves_error_responses_and_unprotected_paths_untouched() -> None:
    error_inner = _json_app({"detail": "Not found"}, status=404)
    async with _client_for(error_inner) as client:
        err = await client.get("/api/v1/market/UNKNOWN.US")
    assert err.status_code == 404
    assert err.json() == {"detail": "Not found"}
    assert "x-financialhub-disclaimer" not in err.headers

    ok_inner = _json_app({"records": []})
    async with _client_for(ok_inner) as client:
        # Prefix boundary: "/api/v1/marketing" must not match "/api/v1/market"
        lookalike = await client.get("/api/v1/marketing")
        quant = await client.get("/api/v1/quant/export")
        exact_prefix = await client.get("/api/v1/market")

    assert lookalike.json() == {"records": []}
    assert "x-financialhub-disclaimer" not in lookalike.headers
    assert quant.json() == {"records": []}
    assert exact_prefix.json()["disclaimer"] == NON_INVESTMENT_ADVICE_DISCLAIMER


@pytest.mark.asyncio
async def test_middleware_passes_non_object_json_body_through_but_still_stamps_headers() -> None:
    inner = _json_app([{"disclaimer": _FORGED_DISCLAIMER}])
    async with _client_for(inner) as client:
        resp = await client.get("/api/v1/intelligence")

    assert resp.status_code == 200
    assert resp.json() == [{"disclaimer": _FORGED_DISCLAIMER}]
    assert resp.headers["x-financialhub-disclaimer"] == "non-investment-advice"
    _assert_valid_utc_iso(resp.headers["x-financialhub-data-timestamp-utc"])


@pytest.mark.asyncio
async def test_middleware_forwards_sse_chunks_immediately_under_protected_prefix() -> None:
    sent: list[dict] = []
    snapshot_before_second_chunk: list[list[dict]] = []

    async def _sse_app(scope, receive, send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/event-stream; charset=utf-8")],
            }
        )
        await send({"type": "http.response.body", "body": b"event: tick\ndata: 1\n\n", "more_body": True})
        snapshot_before_second_chunk.append(list(sent))
        await send({"type": "http.response.body", "body": b"event: tick\ndata: 2\n\n", "more_body": False})

    async def _capture(message) -> None:
        sent.append(message)

    async def _receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    middleware = DisclaimerAndTimestampMiddleware(_sse_app)
    scope = {"type": "http", "method": "GET", "path": "/api/v1/ai/stream", "headers": [], "query_string": b""}
    await middleware(scope, _receive, _capture)

    # First chunk reached the client before the app produced the second one (no buffering)
    assert len(snapshot_before_second_chunk) == 1
    early = snapshot_before_second_chunk[0]
    assert [m["type"] for m in early] == ["http.response.start", "http.response.body"]
    assert early[1]["body"] == b"event: tick\ndata: 1\n\n"

    assert len(sent) == 3
    start_headers = dict(sent[0]["headers"])
    assert b"x-financialhub-disclaimer" not in start_headers
    assert sent[2]["body"] == b"event: tick\ndata: 2\n\n"
    assert sent[2]["more_body"] is False


# ---------------------------------------------------------------------------
# End-to-end through create_app
# ---------------------------------------------------------------------------


_BAR_TS = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)


def _seed_bar(symbol: str = "AAPL.US") -> OHLCVBar:
    return OHLCVBar(
        symbol=symbol,
        bar_timestamp=_BAR_TS,
        open=180.0,
        high=186.0,
        low=179.0,
        close=185.5,
        adjusted_close=185.5,
        volume=100000,
        source="stub",
    )


@pytest.mark.asyncio
async def test_llm_cannot_inject_disclaimer_and_data_timestamp_comes_from_latest_bar(tmp_path) -> None:
    forged_llm_content = json.dumps(
        {
            "summary": "AAPL.US closed at 185.50.",
            "key_points": [],
            "sentiment": "bullish",
            "cited_numbers": [185.5],
            "disclaimer": _FORGED_DISCLAIMER,
            "data_timestamp_utc": "2030-01-01T00:00:00Z",
        }
    )

    def _llm_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": forged_llm_content}}]},
        )

    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'forged.db'}")
    await db.init_db()
    try:
        store = ReadThroughStore(db, _StubMarketProvider())
        await store.upsert_bars([_seed_bar()])
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'forged.db'}",
            llm_enabled=True,
            auth_enabled=False,
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(_llm_handler)) as llm_client:
            app = create_app(
                settings,
                db=db,
                market_store=store,
                llm_gateway=LLMGateway(enabled=True, client=llm_client),
            )
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                r_analysis = await client.post("/api/v1/analysis/AAPL.US", json={})
                r_forecast = await client.get("/api/v1/forecast/AAPL.US")

        for resp in (r_analysis, r_forecast):
            assert resp.status_code == 200
            assert _FORGED_DISCLAIMER not in resp.text
            body = resp.json()
            assert body["disclaimer"] == NON_INVESTMENT_ADVICE_DISCLAIMER
            # Timestamp reflects the latest stored bar, not "now" and not the LLM-forged value
            assert body["data_timestamp_utc"] == "2026-12-16T00:00:00Z"
            assert resp.headers["x-financialhub-data-timestamp-utc"] == "2026-12-16T00:00:00Z"

        # Extra keys from the LLM violate the strict schema -> fail-closed with grounded facts only
        analysis = r_analysis.json()
        assert analysis["status"] == "fail_closed"
        assert analysis["reason"] == "schema_validation_failed"
        assert analysis["grounded_facts"]["latest_close"] == 185.5
        assert r_forecast.json()["narrative"]["status"] == "fail_closed"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_sse_stream_endpoint_is_not_buffered_or_rewritten_by_middleware(tmp_path) -> None:
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'sse.db'}")
    await db.init_db()
    try:
        settings = Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'sse.db'}",
            llm_enabled=False,
            auth_enabled=False,
        )
        app = create_app(
            settings,
            db=db,
            market_store=ReadThroughStore(db, _StubMarketProvider()),
            llm_gateway=LLMGateway(enabled=False),
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            async with client.stream("GET", "/api/v1/stream/events") as resp:
                assert resp.status_code == 200
                assert resp.headers["content-type"].startswith("text/event-stream")
                raw = b"".join([chunk async for chunk in resp.aiter_bytes()]).decode("utf-8")

        assert "x-financialhub-disclaimer" not in resp.headers
        assert raw.startswith("event: heartbeat\ndata: ")
        assert raw.endswith("\n\n")
        data_line = raw.split("\n")[1]
        event_payload = json.loads(data_line[len("data: ") :])
        assert event_payload["event"] == "heartbeat"
        assert event_payload["status"] == "ok"
        assert "disclaimer" not in event_payload
        _assert_valid_utc_iso(event_payload["timestamp_utc"])
    finally:
        await db.close()
