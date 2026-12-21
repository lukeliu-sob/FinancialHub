import type {
  AnalysisResponse,
  AssetClass,
  CredibilityTier,
  HealthResponse,
  IntelligenceListResponse,
  IntelligenceRefreshResponse,
  InstrumentSearchResponse,
  MarketViewResponse,
  UIMode,
  WatchlistFocusResponse,
  WatchlistResponse,
} from "../types/api";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";

export class ApiError extends Error {
  status: number;
  retryAfterSeconds: number | null;

  constructor(status: number, message: string, retryAfterSeconds: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

/** Allow only http:// and https:// URLs to prevent stored javascript:/data: XSS in :href bindings. */
export function safeHref(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url.trim());
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

function buildHeaders(apiToken?: string, hasJsonBody = false): HeadersInit {
  const headers: Record<string, string> = {};
  if (hasJsonBody) {
    headers["Content-Type"] = "application/json";
  }
  if (apiToken && apiToken.trim()) {
    headers["Authorization"] = `Bearer ${apiToken.trim()}`;
  }
  return headers;
}

async function parseError(resp: Response): Promise<ApiError> {
  const retryHeader = resp.headers.get("retry-after");
  const retryAfter = retryHeader ? Number.parseInt(retryHeader, 10) : null;
  const validRetry = retryAfter !== null && Number.isFinite(retryAfter) ? retryAfter : null;

  if (resp.status === 401) {
    return new ApiError(401, "Authentication required: enter a valid API token under \"Connection & Token Settings\" in the sidebar.");
  }
  if (resp.status === 429) {
    const waitHint = validRetry ? ` Retry in ${validRetry} seconds.` : "";
    return new ApiError(429, `Too many requests.${waitHint}`, validRetry);
  }
  if (resp.status >= 500) {
    return new ApiError(resp.status, "Backend service is temporarily unavailable. Please try again later.");
  }

  let detail = `Request failed (${resp.status})`;
  try {
    const contentType = resp.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      const body = (await resp.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail.trim()) {
        detail = body.detail.trim();
      }
    }
  } catch {
    // Keep sanitized fallback message
  }
  return new ApiError(resp.status, detail, validRetry);
}

function assertJsonResponse(resp: Response): void {
  const contentType = (resp.headers.get("content-type") ?? "").toLowerCase();
  if (!contentType.includes("application/json")) {
    throw new ApiError(resp.status, "Server returned a non-JSON response.");
  }
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const resp = await fetch(`${API_BASE}/api/v1/health`, { signal });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  return (await resp.json()) as HealthResponse;
}

export async function fetchMarketView(
  symbol: string,
  mode: UIMode,
  apiToken?: string,
  signal?: AbortSignal,
  options: { startDate?: string | null } = {}
): Promise<MarketViewResponse> {
  const params = new URLSearchParams({ mode });
  // REQ-FH-033: Pro View duration selector; the route serves bars from start_date to today.
  if (options.startDate) params.set("start_date", options.startDate);
  const url = `${API_BASE}/api/v1/market/${encodeURIComponent(symbol)}?${params.toString()}`;
  const resp = await fetch(url, { headers: buildHeaders(apiToken, false), signal });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  const data = (await resp.json()) as MarketViewResponse;
  if (!data || (data.mode !== "beginner" && data.mode !== "pro") || typeof data.symbol !== "string") {
    throw new ApiError(502, "Server returned malformed market data.");
  }
  return data;
}

export async function fetchIntelligence(
  options: {
    symbol?: string;
    tier?: CredibilityTier | null;
    sourceId?: string | null;
    sourceIds?: string[];
    excludeSourceIds?: string[];
    limit?: number;
  } = {},
  apiToken?: string,
  signal?: AbortSignal
): Promise<IntelligenceListResponse> {
  const params = new URLSearchParams();
  if (options.symbol) params.set("symbol", options.symbol);
  if (options.tier) params.set("tier", options.tier);
  if (options.sourceId) params.append("source_id", options.sourceId);
  // REQ-FH-037: repeatable include and exclude lists.
  for (const id of options.sourceIds ?? []) params.append("source_id", id);
  for (const id of options.excludeSourceIds ?? []) params.append("exclude_source_id", id);
  if (options.limit) params.set("limit", String(options.limit));

  const qs = params.toString();
  const url = `${API_BASE}/api/v1/intelligence${qs ? `?${qs}` : ""}`;
  const resp = await fetch(url, { headers: buildHeaders(apiToken, false), signal });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  return (await resp.json()) as IntelligenceListResponse;
}

export async function refreshIntelligence(
  options: { symbol?: string | null; limitPerSource?: number } = {},
  apiToken?: string,
  signal?: AbortSignal
): Promise<IntelligenceRefreshResponse> {
  const url = `${API_BASE}/api/v1/intelligence/refresh`;
  const resp = await fetch(url, {
    method: "POST",
    headers: buildHeaders(apiToken, true),
    body: JSON.stringify({
      symbol: options.symbol ?? null,
      limit_per_source: options.limitPerSource ?? 20,
    }),
    signal,
  });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  return (await resp.json()) as IntelligenceRefreshResponse;
}

/** REQ-FH-034: catalog-only instrument search, 20 results per page, optional filters and offset. */
export async function searchInstruments(
  query: string,
  apiToken?: string,
  signal?: AbortSignal,
  options: { assetClass?: AssetClass | null; listingExchange?: string | null; offset?: number } = {}
): Promise<InstrumentSearchResponse> {
  const params = new URLSearchParams({ q: query });
  if (options.assetClass) params.set("asset_class", options.assetClass);
  if (options.listingExchange) params.set("listing_exchange", options.listingExchange);
  if (options.offset) params.set("offset", String(options.offset));
  const resp = await fetch(`${API_BASE}/api/v1/instruments/search?${params.toString()}`, {
    headers: buildHeaders(apiToken, false),
    signal,
  });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  return (await resp.json()) as InstrumentSearchResponse;
}

/** REQ-FH-022: server-persisted Watchlist. */
export async function fetchWatchlist(apiToken?: string, signal?: AbortSignal): Promise<WatchlistResponse> {
  const resp = await fetch(`${API_BASE}/api/v1/watchlist`, { headers: buildHeaders(apiToken, false), signal });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  return (await resp.json()) as WatchlistResponse;
}

/** REQ-FH-024: deterministic Focus Items for the Watchlist view. */
export async function fetchWatchlistFocus(apiToken?: string, signal?: AbortSignal): Promise<WatchlistFocusResponse> {
  const resp = await fetch(`${API_BASE}/api/v1/watchlist/focus`, { headers: buildHeaders(apiToken, false), signal });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  return (await resp.json()) as WatchlistFocusResponse;
}

async function mutateWatchlist(method: "PUT" | "DELETE", symbol: string, apiToken?: string): Promise<WatchlistResponse> {
  const url = `${API_BASE}/api/v1/watchlist/${encodeURIComponent(symbol)}`;
  const resp = await fetch(url, { method, headers: buildHeaders(apiToken, false) });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  return (await resp.json()) as WatchlistResponse;
}

export function addWatchlistSymbol(symbol: string, apiToken?: string): Promise<WatchlistResponse> {
  return mutateWatchlist("PUT", symbol, apiToken);
}

export function removeWatchlistSymbol(symbol: string, apiToken?: string): Promise<WatchlistResponse> {
  return mutateWatchlist("DELETE", symbol, apiToken);
}

export async function fetchAnalysis(
  symbol: string,
  promptTask: string,
  apiToken?: string,
  signal?: AbortSignal
): Promise<AnalysisResponse> {
  const url = `${API_BASE}/api/v1/analysis/${encodeURIComponent(symbol)}`;
  const resp = await fetch(url, {
    method: "POST",
    headers: buildHeaders(apiToken, true),
    body: JSON.stringify({ prompt_task: promptTask, limit_intelligence: 10 }),
    signal,
  });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  return (await resp.json()) as AnalysisResponse;
}
