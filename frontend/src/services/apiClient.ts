import type { AnalysisResponse, MarketViewResponse, UIMode } from "../types/api";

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
    return new ApiError(401, "Authentication required. Enter your API token to access cloud endpoints.");
  }
  if (resp.status === 429) {
    const waitHint = validRetry ? ` Retry after ${validRetry}s.` : "";
    return new ApiError(429, `Rate limit exceeded.${waitHint}`, validRetry);
  }
  if (resp.status >= 500) {
    return new ApiError(resp.status, "Backend service temporarily unavailable. Please try again shortly.");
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
    throw new ApiError(resp.status, "Unexpected non-JSON response from API endpoint.");
  }
}

export async function fetchMarketView(
  symbol: string,
  mode: UIMode,
  apiToken?: string,
  signal?: AbortSignal
): Promise<MarketViewResponse> {
  const url = `${API_BASE}/api/v1/market/${encodeURIComponent(symbol)}?mode=${encodeURIComponent(mode)}`;
  const resp = await fetch(url, { headers: buildHeaders(apiToken, false), signal });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  const data = (await resp.json()) as MarketViewResponse;
  if (!data || (data.mode !== "beginner" && data.mode !== "pro") || typeof data.symbol !== "string") {
    throw new ApiError(502, "Malformed market view payload from server.");
  }
  return data;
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

export async function downloadQuantExport(
  endpointPath: string,
  symbol: string,
  apiToken?: string
): Promise<void> {
  const url = `${API_BASE}${endpointPath}`;
  const resp = await fetch(url, { headers: buildHeaders(apiToken, false) });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  assertJsonResponse(resp);
  const blob = await resp.blob();
  const objectUrl = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = `${symbol.replace(/[^A-Za-z0-9._-]/g, "_")}_quant_export.json`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}
