"""Cloud authentication and per-client sliding-window rate limiting (REQ-FH-007).

When AUTH_ENABLED=true:
- All non-health routes reject missing/invalid tokens with HTTP 401 (fail-closed if auth_secret is empty).
- Per-client sliding-window rate limiting rejects bursts with HTTP 429 + Retry-After.
- Health endpoints (/health, /healthz, /api/v1/health) remain publicly accessible for container probes.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import math
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Callable

from starlette.types import ASGIApp, Receive, Scope, Send

PUBLIC_HEALTH_PATHS: frozenset[str] = frozenset({"/health", "/healthz", "/api/v1/health"})


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after_seconds: int


class SlidingWindowRateLimiter:
    """Async-safe per-client sliding-window rate limiter with bounded memory and injectable clock."""

    def __init__(
        self,
        *,
        max_requests: int = 60,
        window_seconds: float = 60.0,
        max_clients: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_requests <= 0:
            raise ValueError("max_requests must be positive.")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive.")
        if max_clients <= 0:
            raise ValueError("max_clients must be positive.")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_clients = max_clients
        self._clock = clock
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = asyncio.Lock()

    async def check(self, client_key: str) -> RateLimitDecision:
        now = self._clock()
        cutoff = now - self.window_seconds
        async with self._lock:
            bucket = self._buckets.get(client_key)
            if bucket is not None:
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                if not bucket:
                    del self._buckets[client_key]
                    bucket = None

            if bucket is None:
                if len(self._buckets) >= self.max_clients:
                    self._buckets.popitem(last=False)
                bucket = deque()
                self._buckets[client_key] = bucket
            else:
                self._buckets.move_to_end(client_key)

            if len(bucket) >= self.max_requests:
                oldest = bucket[0]
                retry_after = max(1, int(math.ceil(oldest + self.window_seconds - now)))
                return RateLimitDecision(allowed=False, remaining=0, retry_after_seconds=retry_after)

            bucket.append(now)
            remaining = max(0, self.max_requests - len(bucket))
            return RateLimitDecision(allowed=True, remaining=remaining, retry_after_seconds=0)


def _extract_token(headers: dict[bytes, bytes]) -> str | None:
    auth_header = headers.get(b"authorization", b"").decode("latin-1").strip()
    if auth_header:
        parts = auth_header.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
        return None
    api_key = headers.get(b"x-api-key", b"").decode("latin-1").strip()
    return api_key or None


async def _send_json_error(
    send: Send,
    status_code: int,
    detail: str,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("latin-1")),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status_code, "headers": headers})
    await send({"type": "http.response.body", "body": body, "more_body": False})


def resolve_client_key(scope: Scope, trust_proxy_headers: bool = False) -> str:
    """Per-client key shared by all rate limiters (REQ-FH-007, REQ-FH-018)."""
    headers = {k.lower(): v for k, v in scope.get("headers", [])}
    if trust_proxy_headers:
        real_ip = headers.get(b"x-real-ip", b"").decode("latin-1").strip()
        if real_ip:
            return real_ip
        xff = headers.get(b"x-forwarded-for", b"").decode("latin-1").strip()
        if xff:
            # Rightmost hop added by trusted reverse proxy (never leftmost client-controlled hop)
            return xff.rsplit(",", 1)[-1].strip()
    client = scope.get("client")
    if client and len(client) >= 1 and client[0]:
        return str(client[0])
    return "unknown"


class AuthAndRateLimitMiddleware:
    """Pure ASGI middleware enforcing REQ-FH-007 token authentication and rate limiting."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        auth_enabled: bool = False,
        auth_secret: str = "",
        rate_limiter: SlidingWindowRateLimiter | None = None,
        public_paths: frozenset[str] = PUBLIC_HEALTH_PATHS,
        trust_proxy_headers: bool = False,
    ) -> None:
        self.app = app
        self.auth_enabled = auth_enabled
        self.auth_secret = auth_secret.strip()
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter(max_requests=60, window_seconds=60.0)
        self.public_paths = public_paths
        self.trust_proxy_headers = trust_proxy_headers

    def _client_key(self, scope: Scope, headers: dict[bytes, bytes]) -> str:
        return resolve_client_key(scope, self.trust_proxy_headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        # Allow health checks and CORS preflight without authentication
        if path in self.public_paths or method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        if not self.auth_enabled:
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        client_key = self._client_key(scope, headers)

        # Rate-limit BEFORE token verification to block unauthenticated brute-force attempts
        decision = await self.rate_limiter.check(client_key)
        if not decision.allowed:
            await _send_json_error(
                send,
                429,
                "Rate limit exceeded",
                extra_headers=[(b"retry-after", str(decision.retry_after_seconds).encode("latin-1"))],
            )
            return

        token = _extract_token(headers)

        # Fail closed when AUTH_ENABLED=true; compare raw bytes so non-ASCII headers never raise TypeError
        if (
            not self.auth_secret
            or not token
            or not hmac.compare_digest(token.encode("latin-1"), self.auth_secret.encode("utf-8"))
        ):
            await _send_json_error(
                send,
                401,
                "Unauthorized",
                extra_headers=[(b"www-authenticate", b"Bearer")],
            )
            return

        await self.app(scope, receive, send)
