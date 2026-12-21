"""FastAPI REST & SSE application for FinancialHub (M3.3).

Wires together:
- AuthAndRateLimitMiddleware (REQ-FH-007)
- DisclaimerAndTimestampMiddleware (REQ-FH-004)
- ReadThroughStore (REQ-FH-005), IntelligencePipeline (REQ-FH-006), QuantExporter (REQ-FH-001)
- LLMGateway & prompt-injection guardrails (REQ-FH-002, REQ-FH-003)
- Beginner/Pro view models (REQ-FH-010)
- Instrument Catalog search (REQ-FH-034, superseding REQ-FH-021) and server-persisted Watchlist (REQ-FH-022)
- Deterministic Focus Items for the Watchlist view (REQ-FH-024)
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, AsyncIterator, Literal, Sequence

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from backend.ai.gateway import LLMGateway
from backend.api.auth import AuthAndRateLimitMiddleware, SlidingWindowRateLimiter, resolve_client_key
from backend.api.middleware import DisclaimerAndTimestampMiddleware
from backend.api.view_models import (
    LONG_HISTORY_ASSET_CLASSES,
    LONG_HISTORY_DAYS,
    UIMode,
    build_market_view,
    to_intelligence_card,
)
from backend.core.config import Settings
from backend.core.focus import (
    FOCUS_MAX_ITEMS,
    FOCUS_SCORE_THRESHOLD,
    FOCUS_WINDOW,
    build_profile,
    rank_focus_items,
)
from backend.core.indicators import (
    compute_annualized_volatility,
    compute_rsi,
    compute_sma,
    extract_adjusted_closes,
)
from backend.core.models import (
    AssetClass,
    CanonicalSymbol,
    CredibilityTier,
    IntelligenceItem,
    ensure_utc,
)
from backend.providers.base import ProviderUnavailableError
from backend.providers.market.registry import build_default_market_provider
from backend.providers.news.pipeline import IntelligencePipeline, build_default_pipeline
from backend.quant.exporter import QuantExporter
from backend.storage.database import (
    ArticleTextStatus,
    DatabaseManager,
    IntelligenceArticleTextORM,
    IntelligenceItemORM,
)
from backend.storage.instrument_catalog import (
    SEARCH_MAX_OFFSET,
    SEARCH_MAX_RESULTS,
    InstrumentCatalog,
    InvalidSearchQuery,
)
from backend.providers.catalog.sources import LISTING_EXCHANGES
from backend.storage.market_store import ReadThroughStore
from backend.storage.watchlist_store import WatchlistFullError, WatchlistStore


class AnalysisRequest(BaseModel):
    prompt_task: str = Field(default="Summarize recent price action and news impact.", min_length=1, max_length=500)
    limit_intelligence: int = Field(default=10, ge=0, le=50)


# REQ-FH-018: on-demand ingestion budget per client, enforced independent of AUTH_ENABLED.
REFRESH_MAX_REQUESTS = 6
REFRESH_WINDOW_SECONDS = 60.0
# REQ-FH-037: cap on repeated source_id / exclude_source_id values.
MAX_SOURCE_FILTER_VALUES = 20


class IntelligenceRefreshRequest(BaseModel):
    symbol: str | None = Field(default=None, max_length=32)
    limit_per_source: int = Field(default=20, ge=1, le=50)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


logger = logging.getLogger(__name__)


async def _load_recent_intelligence(
    db: DatabaseManager,
    *,
    symbol: str | None = None,
    tier: CredibilityTier | None = None,
    source_id: str | None = None,
    source_ids: Sequence[str] | None = None,
    exclude_source_ids: Sequence[str] | None = None,
    since: datetime | None = None,
    limit: int = 20,
    include_full_text: bool = False,
) -> list[IntelligenceItem]:
    canonical_filter = str(CanonicalSymbol.normalize(symbol)) if symbol else None
    include = _clean_ids(([source_id] if source_id else []) + list(source_ids or []))
    exclude = _clean_ids(exclude_source_ids or [])
    full_texts: dict[str, str] = {}
    async with db.session_factory() as session:
        stmt = select(IntelligenceItemORM).order_by(IntelligenceItemORM.published_at.desc())
        if tier is not None:
            stmt = stmt.where(IntelligenceItemORM.credibility_tier == tier.value)
        # REQ-FH-037: include list, then exclude list; the limit applies after both.
        if include:
            stmt = stmt.where(IntelligenceItemORM.source_id.in_(include))
        if exclude:
            stmt = stmt.where(IntelligenceItemORM.source_id.not_in(exclude))
        if since is not None:
            stmt = stmt.where(IntelligenceItemORM.published_at >= since)
        if canonical_filter is not None:
            stmt = stmt.where(IntelligenceItemORM.related_symbols_json.contains(f'"{canonical_filter}"'))
        stmt = stmt.limit(limit * 3)
        rows = (await session.execute(stmt)).scalars().all()
        if include_full_text and rows:
            # REQ-FH-040: attach fetched article text for prompt construction only.
            text_stmt = select(
                IntelligenceArticleTextORM.content_hash, IntelligenceArticleTextORM.full_text
            ).where(
                IntelligenceArticleTextORM.content_hash.in_([r.content_hash for r in rows]),
                IntelligenceArticleTextORM.full_text_status == ArticleTextStatus.OK.value,
            )
            full_texts = {h: t for h, t in (await session.execute(text_stmt)).all() if t}

    items: list[IntelligenceItem] = []
    for row in rows:
        try:
            related = json.loads(row.related_symbols_json) if row.related_symbols_json else []
            if not isinstance(related, list):
                related = []
            if canonical_filter and canonical_filter not in related:
                continue
            items.append(
                IntelligenceItem(
                    source_id=row.source_id,
                    source_type=row.source_type,
                    credibility_tier=CredibilityTier(row.credibility_tier),
                    title=row.title,
                    url=row.url,
                    raw_text=row.raw_text,
                    published_at=_as_utc(row.published_at),
                    ingested_at=_as_utc(row.ingested_at),
                    content_hash=row.content_hash,
                    related_symbols=related,
                    category=row.category,
                    sentiment_score=row.sentiment_score,
                    full_text=full_texts.get(row.content_hash),
                )
            )
        except Exception as exc:
            logger.warning("Skipping malformed intelligence row id=%s: %s", getattr(row, "id", "?"), type(exc).__name__)
            continue
        if len(items) >= limit:
            break
    return items


def _clean_ids(values: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(v.strip() for v in values if v and v.strip()))


async def _load_intelligence_facets(
    db: DatabaseManager,
    *,
    symbol: str | None = None,
) -> tuple[dict[str, int], list[str], dict[str, str]]:
    canonical_filter = str(CanonicalSymbol.normalize(symbol)) if symbol else None
    tier_counts: dict[str, int] = {
        CredibilityTier.T1_OFFICIAL.value: 0,
        CredibilityTier.T2_MEDIA.value: 0,
        CredibilityTier.T3_SOCIAL.value: 0,
    }
    async with db.session_factory() as session:
        tier_stmt = select(
            IntelligenceItemORM.credibility_tier,
            func.count(IntelligenceItemORM.id),
        ).group_by(IntelligenceItemORM.credibility_tier)
        src_stmt = (
            select(IntelligenceItemORM.source_id, IntelligenceItemORM.credibility_tier)
            .distinct()
            .order_by(IntelligenceItemORM.source_id.asc())
        )
        if canonical_filter is not None:
            like_pattern = f'"{canonical_filter}"'
            tier_stmt = tier_stmt.where(IntelligenceItemORM.related_symbols_json.contains(like_pattern))
            src_stmt = src_stmt.where(IntelligenceItemORM.related_symbols_json.contains(like_pattern))

        for tier_val, cnt in (await session.execute(tier_stmt)).all():
            if tier_val in tier_counts:
                tier_counts[tier_val] = int(cnt)
        source_tiers: dict[str, str] = {}
        for src, tier_val in (await session.execute(src_stmt)).all():
            if src and str(src) not in source_tiers:
                source_tiers[str(src)] = str(tier_val)
    return tier_counts, list(source_tiers), source_tiers


def create_app(
    settings: Settings | None = None,
    *,
    db: DatabaseManager | None = None,
    market_store: ReadThroughStore | None = None,
    pipeline: IntelligencePipeline | None = None,
    exporter: QuantExporter | None = None,
    llm_gateway: LLMGateway | None = None,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    refresh_rate_limiter: SlidingWindowRateLimiter | None = None,
    instrument_catalog: InstrumentCatalog | None = None,
    watchlist_store: WatchlistStore | None = None,
) -> FastAPI:
    """Factory creating a configured FinancialHub FastAPI instance."""
    cfg = settings or Settings.from_env()
    db_mgr = db or DatabaseManager(cfg.database_url)
    owns_db = db is None

    store = market_store or ReadThroughStore(db_mgr, build_default_market_provider(cfg.eodhd_api_key))
    intel_pipeline = pipeline if pipeline is not None else build_default_pipeline(db_mgr, cfg)
    quant_exporter = exporter or QuantExporter(db_mgr)
    catalog = instrument_catalog or InstrumentCatalog(db_mgr)
    watchlist = watchlist_store or WatchlistStore(db_mgr)
    gateway = llm_gateway or LLMGateway.from_settings(cfg)
    limiter = rate_limiter or SlidingWindowRateLimiter(max_requests=60, window_seconds=60.0)
    refresh_limiter = refresh_rate_limiter or SlidingWindowRateLimiter(
        max_requests=REFRESH_MAX_REQUESTS, window_seconds=REFRESH_WINDOW_SECONDS
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await db_mgr.init_db()
        try:
            yield
        finally:
            if owns_db:
                await db_mgr.close()

    app = FastAPI(
        title="FinancialHub API",
        version="0.1.0",
        lifespan=lifespan,
    )

    # Store wired services on app.state for inspection/testing
    app.state.settings = cfg
    app.state.db = db_mgr
    app.state.market_store = store
    app.state.pipeline = intel_pipeline
    app.state.exporter = quant_exporter
    app.state.llm_gateway = gateway
    app.state.instrument_catalog = catalog
    app.state.watchlist_store = watchlist

    # Middleware execution order (outermost added last):
    # CORS -> AuthAndRateLimit -> DisclaimerAndTimestamp -> Router
    app.add_middleware(DisclaimerAndTimestampMiddleware)
    app.add_middleware(
        AuthAndRateLimitMiddleware,
        auth_enabled=cfg.auth_enabled,
        auth_secret=cfg.auth_secret,
        rate_limiter=limiter,
        trust_proxy_headers=cfg.trust_proxy_headers,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    )

    @app.get("/health")
    @app.get("/api/v1/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "llm_enabled": gateway.enabled,
            "auth_enabled": cfg.auth_enabled,
            "timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }

    @app.get("/api/v1/market/{symbol}")
    async def get_market_view(
        symbol: str,
        mode: UIMode = Query(default=UIMode.BEGINNER),
        start_date: date | None = Query(default=None),
        end_date: date | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            canonical = str(CanonicalSymbol.normalize(symbol))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        record = await catalog.get(canonical)
        asset_class = record.asset_class if record is not None else None
        end_d = end_date or datetime.now(timezone.utc).date()
        # REQ-FH-027: INDEX/FUTURE cards need 252 bars for the 52-week high.
        default_days = LONG_HISTORY_DAYS if asset_class in LONG_HISTORY_ASSET_CLASSES else 90
        start_d = start_date or (end_d - timedelta(days=default_days))
        if start_d > end_d:
            raise HTTPException(status_code=400, detail="start_date must be <= end_date.")

        try:
            bars = await store.get_ohlcv(canonical, start_d, end_d)
        except ProviderUnavailableError:
            bars = await quant_exporter.export_ohlcv(
                canonical,
                as_of_ts=datetime.now(timezone.utc),
            )

        # REQ-FH-018: GET routes never trigger ingestion; use POST /api/v1/intelligence/refresh.
        items = await _load_recent_intelligence(db_mgr, symbol=canonical, limit=15)
        view = build_market_view(canonical, bars, items, mode=mode, asset_class=asset_class)
        return view.model_dump(mode="json")

    @app.get("/api/v1/intelligence")
    async def get_intelligence(
        symbol: str | None = Query(default=None),
        tier: CredibilityTier | None = Query(default=None),
        source_id: list[str] | None = Query(default=None),
        exclude_source_id: list[str] | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        try:
            if symbol:
                CanonicalSymbol.normalize(symbol)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # REQ-FH-037: repeatable include and exclude lists, at most 20 values each.
        for name, values in (("source_id", source_id), ("exclude_source_id", exclude_source_id)):
            if values and len(values) > MAX_SOURCE_FILTER_VALUES:
                raise HTTPException(
                    status_code=422,
                    detail=f"{name} accepts at most {MAX_SOURCE_FILTER_VALUES} values.",
                )

        items = await _load_recent_intelligence(
            db_mgr,
            symbol=symbol,
            tier=tier,
            source_ids=source_id,
            exclude_source_ids=exclude_source_id,
            limit=limit,
        )
        tier_counts, available_sources, source_tiers = await _load_intelligence_facets(db_mgr, symbol=symbol)
        return {
            "count": len(items),
            "total_cached": sum(tier_counts.values()),
            "tier_counts": tier_counts,
            "available_sources": available_sources,
            "source_tiers": source_tiers,
            "items": [to_intelligence_card(item).model_dump(mode="json") for item in items],
            "data_timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }

    @app.post("/api/v1/intelligence/refresh")
    async def refresh_intelligence(
        http_request: Request, request: IntelligenceRefreshRequest | None = None
    ) -> dict[str, Any]:
        # REQ-FH-018: count every attempt before any outbound work, regardless of AUTH_ENABLED.
        decision = await refresh_limiter.check(resolve_client_key(http_request.scope, cfg.trust_proxy_headers))
        if not decision.allowed:
            raise HTTPException(
                status_code=429,
                detail="Intelligence refresh rate limit exceeded",
                headers={"Retry-After": str(decision.retry_after_seconds)},
            )
        req = request or IntelligenceRefreshRequest()
        canonical: str | None = None
        if req.symbol and req.symbol.strip():
            try:
                canonical = str(CanonicalSymbol.normalize(req.symbol))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        summary = await intel_pipeline.run_once(
            query=canonical,
            limit_per_source=req.limit_per_source,
        )
        return {
            "status": "ok",
            "symbol": canonical,
            "items_persisted": summary.items_persisted,
            "duplicates_skipped": summary.duplicates_skipped,
            "reports": [asdict(r) for r in summary.reports],
            "data_timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }

    @app.get("/api/v1/instruments/search")
    async def search_instruments(
        q: str = Query(..., min_length=1, max_length=32),
        limit: int = Query(default=SEARCH_MAX_RESULTS, ge=1, le=SEARCH_MAX_RESULTS),
        offset: int = Query(default=0, ge=0, le=SEARCH_MAX_OFFSET),
        asset_class: AssetClass | None = Query(default=None),
        listing_exchange: str | None = Query(default=None),
    ) -> dict[str, Any]:
        # REQ-FH-034: answered from the local Instrument Catalog only, never a Market Provider.
        exchange = listing_exchange.strip().upper() if listing_exchange is not None else None
        if exchange is not None and exchange not in LISTING_EXCHANGES:
            raise HTTPException(
                status_code=422, detail=f"listing_exchange must be one of {', '.join(LISTING_EXCHANGES)}."
            )
        try:
            page = await catalog.search_page(
                q, limit, offset=offset, asset_class=asset_class, listing_exchange=exchange
            )
        except InvalidSearchQuery as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "query": q.strip(),
            "count": len(page.results),
            "total": page.total,
            "offset": offset,
            "results": [r.model_dump(mode="json") for r in page.results],
        }

    async def _watchlist_payload() -> dict[str, Any]:
        entries = await watchlist.list_entries()
        info = await catalog.get_many([e.symbol for e in entries])
        items = []
        for e in entries:
            rec = info.get(e.symbol)
            items.append(
                {
                    "symbol": e.symbol,
                    "added_at": e.added_at.isoformat().replace("+00:00", "Z"),
                    "name_en": rec.name_en if rec else None,
                    "asset_class": rec.asset_class.value if rec else None,
                    "listing_exchange": rec.listing_exchange if rec else None,
                }
            )
        return {"count": len(items), "max_entries": watchlist.max_entries, "items": items}

    @app.get("/api/v1/watchlist")
    async def get_watchlist() -> dict[str, Any]:
        return await _watchlist_payload()

    @app.get("/api/v1/watchlist/focus")
    async def get_watchlist_focus() -> dict[str, Any]:
        # REQ-FH-024: deterministic similarity ranking; no LLM, no ingestion (REQ-FH-018).
        now = datetime.now(timezone.utc)
        entries = await watchlist.list_entries()
        info = await catalog.get_many([e.symbol for e in entries])
        profiles = [
            build_profile(e.symbol, info[e.symbol].name_en if e.symbol in info else None) for e in entries
        ]
        items = await _load_recent_intelligence(db_mgr, since=now - FOCUS_WINDOW, limit=500)
        focus = rank_focus_items(items, profiles, now=now)
        return {
            "window_hours": int(FOCUS_WINDOW.total_seconds() // 3600),
            "threshold": FOCUS_SCORE_THRESHOLD,
            "max_items": FOCUS_MAX_ITEMS,
            "count": len(focus),
            "items": [
                {
                    "symbol": f.symbol,
                    "score": f.score,
                    "matched_terms": list(f.matched_terms),
                    "source_count": f.source_count,
                    "sources": list(f.sources),
                    "duplicate_count": f.duplicate_count,
                    "card": to_intelligence_card(f.item).model_dump(mode="json"),
                }
                for f in focus
            ],
            "data_timestamp_utc": now.isoformat().replace("+00:00", "Z"),
        }

    @app.put("/api/v1/watchlist/{symbol}")
    async def add_watchlist_symbol(symbol: str) -> dict[str, Any]:
        # REQ-FH-022: only active Instrument Catalog entries can be added.
        rec = None
        try:
            rec = await catalog.get_active(str(CanonicalSymbol.normalize(symbol)))
        except ValueError:
            rec = None
        if rec is None:
            raise HTTPException(status_code=404, detail="Symbol is not an active Instrument Catalog entry.")
        try:
            await watchlist.add(rec.symbol)
        except WatchlistFullError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return await _watchlist_payload()

    @app.delete("/api/v1/watchlist/{symbol}")
    async def remove_watchlist_symbol(symbol: str) -> dict[str, Any]:
        try:
            removed = await watchlist.remove(symbol)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Symbol is not on the Watchlist.") from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Symbol is not on the Watchlist.")
        return await _watchlist_payload()

    @app.post("/api/v1/analysis/{symbol}")
    async def analyze_symbol(symbol: str, request: AnalysisRequest | None = None) -> dict[str, Any]:
        try:
            canonical = str(CanonicalSymbol.normalize(symbol))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        req = request or AnalysisRequest()
        now_utc = datetime.now(timezone.utc)
        bars = await quant_exporter.export_ohlcv(canonical, as_of_ts=now_utc)
        closes = extract_adjusted_closes(bars)
        sma20 = compute_sma(closes, 20) if closes else []
        rsi14 = compute_rsi(closes, 14) if closes else []

        grounded_facts: dict[str, Any] = {
            "symbol": canonical,
            "latest_close": closes[-1] if closes else None,
            "sma20": next((v for v in reversed(sma20) if v is not None), None),
            "rsi14": next((v for v in reversed(rsi14) if v is not None), None),
        }
        items = await _load_recent_intelligence(
            db_mgr, symbol=canonical, limit=req.limit_intelligence, include_full_text=True
        )
        result = await gateway.analyze_with_guardrails(
            req.prompt_task,
            grounded_facts=grounded_facts,
            intelligence_items=items,
        )
        data_ts = (
            bars[-1].bar_timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            if bars
            else now_utc.isoformat().replace("+00:00", "Z")
        )
        payload = result.model_dump(mode="json")
        payload["data_timestamp_utc"] = data_ts
        return payload

    @app.get("/api/v1/forecast/{symbol}")
    async def forecast_symbol(symbol: str) -> dict[str, Any]:
        try:
            canonical = str(CanonicalSymbol.normalize(symbol))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        now_utc = datetime.now(timezone.utc)
        bars = await quant_exporter.export_ohlcv(canonical, as_of_ts=now_utc)
        closes = extract_adjusted_closes(bars)
        sma20 = next((v for v in reversed(compute_sma(closes, 20)) if v is not None), None) if closes else None
        rsi14 = next((v for v in reversed(compute_rsi(closes, 14)) if v is not None), None) if closes else None
        vol = compute_annualized_volatility(closes) if len(closes) >= 2 else None

        direction = "neutral"
        if closes and sma20 is not None:
            direction = "uptrend" if closes[-1] >= sma20 else "downtrend"

        grounded_facts = {
            "symbol": canonical,
            "latest_close": closes[-1] if closes else None,
            "sma20": sma20,
            "rsi14": rsi14,
            "annualized_volatility": vol,
            "deterministic_signal": direction,
        }
        narrative = await gateway.analyze_with_guardrails(
            f"Explain the deterministic trend signal ({direction}) for {canonical}.",
            grounded_facts=grounded_facts,
        )
        data_ts = (
            bars[-1].bar_timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            if bars
            else now_utc.isoformat().replace("+00:00", "Z")
        )
        return {
            "symbol": canonical,
            "deterministic_signal": direction,
            "grounded_facts": grounded_facts,
            "narrative": narrative.model_dump(mode="json"),
            "data_timestamp_utc": data_ts,
        }

    @app.get("/api/v1/quant/export")
    async def quant_export(
        as_of_ts: datetime = Query(...),
        dataset: Literal["ohlcv", "intelligence"] = Query(default="ohlcv"),
        symbol: str | None = Query(default=None),
        tier: CredibilityTier | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            cutoff = ensure_utc(as_of_ts)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if dataset == "ohlcv":
            if not symbol:
                raise HTTPException(status_code=400, detail="symbol is required for dataset=ohlcv.")
            try:
                bars = await quant_exporter.export_ohlcv(symbol, as_of_ts=cutoff)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {
                "dataset": "ohlcv",
                "as_of_ts": cutoff.isoformat().replace("+00:00", "Z"),
                "count": len(bars),
                "records": [b.model_dump(mode="json") for b in bars],
            }

        tiers = [tier] if tier is not None else None
        try:
            items = await quant_exporter.export_intelligence(as_of_ts=cutoff, tiers=tiers, symbol=symbol)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "dataset": "intelligence",
            "as_of_ts": cutoff.isoformat().replace("+00:00", "Z"),
            "count": len(items),
            "records": [i.model_dump(mode="json") for i in items],
        }

    @app.get("/api/v1/stream/events")
    async def stream_events() -> StreamingResponse:
        async def event_generator() -> AsyncIterator[str]:
            payload = {
                "event": "heartbeat",
                "status": "ok",
                "timestamp_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            yield f"event: heartbeat\ndata: {json.dumps(payload)}\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    return app


app = create_app()
