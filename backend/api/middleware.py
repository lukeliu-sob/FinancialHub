"""Deterministic disclaimer and UTC timestamp middleware (REQ-FH-004).

Implemented as pure ASGI middleware so SSE streams pass through unbuffered while
every JSON analysis, market, intelligence, and forecast response deterministically
carries a non-investment-advice disclaimer and UTC data timestamp independent of
LLM prompt wording.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

NON_INVESTMENT_ADVICE_DISCLAIMER = (
    "Informational purposes only — not investment advice. "
    "Automated summaries, indicators, and experimental forecasts do not guarantee future results."
)

DEFAULT_PROTECTED_PREFIXES: tuple[str, ...] = (
    "/api/v1/market",
    "/api/v1/analysis",
    "/api/v1/forecast",
    "/api/v1/intelligence",
    "/api/v1/ai",
)


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_utc_timestamp(value: Any) -> str:
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is not None and parsed.tzinfo.utcoffset(parsed) is not None:
                return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except ValueError:
            pass
    return _utc_iso_now()


class DisclaimerAndTimestampMiddleware:
    """ASGI middleware enforcing REQ-FH-004 on financial analysis and forecast JSON responses."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        path_prefixes: tuple[str, ...] = DEFAULT_PROTECTED_PREFIXES,
        disclaimer: str = NON_INVESTMENT_ADVICE_DISCLAIMER,
    ) -> None:
        self.app = app
        self.path_prefixes = path_prefixes
        self.disclaimer = disclaimer

    def _matches_path(self, path: str) -> bool:
        return any(path == prefix or path.startswith(f"{prefix}/") for prefix in self.path_prefixes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._matches_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        status_code = 200
        raw_headers: list[tuple[bytes, bytes]] = []
        body_chunks: list[bytes] = []
        is_json = False
        buffered = False

        async def intercept_send(message: Message) -> None:
            nonlocal status_code, raw_headers, is_json, buffered

            if message["type"] == "http.response.start":
                status_code = message["status"]
                raw_headers = list(message.get("headers", []))
                content_type = ""
                for k, v in raw_headers:
                    if k.lower() == b"content-type":
                        content_type = v.decode("latin-1").lower()
                        break
                is_json = 200 <= status_code < 300 and "application/json" in content_type
                if is_json:
                    buffered = True
                    return
                await send(message)
                return

            if message["type"] == "http.response.body":
                if not buffered:
                    await send(message)
                    return

                body_chunks.append(message.get("body", b""))
                if message.get("more_body", False):
                    return

                full_body = b"".join(body_chunks)
                ts_utc = _utc_iso_now()
                final_body = full_body

                try:
                    payload = json.loads(full_body.decode("utf-8"))
                    if isinstance(payload, dict):
                        ts_utc = _normalize_utc_timestamp(payload.get("data_timestamp_utc"))
                        # Always overwrite disclaimer deterministically (cannot be suppressed by LLM)
                        payload["disclaimer"] = self.disclaimer
                        payload["data_timestamp_utc"] = ts_utc
                        final_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass

                filtered_headers = [
                    (k, v)
                    for k, v in raw_headers
                    if k.lower()
                    not in {
                        b"content-length",
                        b"x-financialhub-disclaimer",
                        b"x-financialhub-data-timestamp-utc",
                    }
                ]
                filtered_headers.append((b"content-length", str(len(final_body)).encode("latin-1")))
                filtered_headers.append((b"x-financialhub-disclaimer", b"non-investment-advice"))
                filtered_headers.append((b"x-financialhub-data-timestamp-utc", ts_utc.encode("latin-1")))

                await send(
                    {
                        "type": "http.response.start",
                        "status": status_code,
                        "headers": filtered_headers,
                    }
                )
                await send(
                    {
                        "type": "http.response.body",
                        "body": final_body,
                        "more_body": False,
                    }
                )
                return

            await send(message)

        await self.app(scope, receive, intercept_send)
