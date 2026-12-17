import type {
  AnalysisResponse,
  CredibilityTier,
  HealthResponse,
  IntelligenceListResponse,
  IntelligenceRefreshResponse,
  MarketViewResponse,
  UIMode,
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
    return new ApiError(401, "需要认证：请在侧边栏「连接与 Token 设置」中输入有效的 API Token。");
  }
  if (resp.status === 429) {
    const waitHint = validRetry ? ` 请在 ${validRetry} 秒后重试。` : "";
    return new ApiError(429, `请求过于频繁。${waitHint}`, validRetry);
  }
  if (resp.status >= 500) {
    return new ApiError(resp.status, "后端服务暂时不可用，请稍后重试。");
  }

  let detail = `请求失败 (${resp.status})`;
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
    throw new ApiError(resp.status, "服务端返回了非 JSON 响应。");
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
  refreshNews = false
): Promise<MarketViewResponse> {
  const params = new URLSearchParams({ mode });
  if (refreshNews) {
    params.set("refresh_news", "true");
  }
  const url = `${API_BASE}/api/v1/market/${encodeURIComponent(symbol)}?${params.toString()}`;
  const resp = await fetch(url, { headers: buildHeaders(apiToken, false), signal });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  const data = (await resp.json()) as MarketViewResponse;
  if (!data || (data.mode !== "beginner" && data.mode !== "pro") || typeof data.symbol !== "string") {
    throw new ApiError(502, "服务端返回的行情数据结构异常。");
  }
  return data;
}

export async function fetchIntelligence(
  options: {
    symbol?: string;
    tier?: CredibilityTier | null;
    sourceId?: string | null;
    limit?: number;
  } = {},
  apiToken?: string,
  signal?: AbortSignal
): Promise<IntelligenceListResponse> {
  const params = new URLSearchParams();
  if (options.symbol) params.set("symbol", options.symbol);
  if (options.tier) params.set("tier", options.tier);
  if (options.sourceId) params.set("source_id", options.sourceId);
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
