/** REQ-FH-038: News Hub source include/exclude filter, kept in browser localStorage. */

import type { CredibilityTier } from "../types/api";

export type SourceMode = "all" | "include" | "exclude";

export interface SourceFilter {
  mode: SourceMode;
  selected: string[];
  /** Last seen source IDs and tiers, so checkboxes render before the first response. */
  knownSources: Record<string, CredibilityTier>;
}

export interface SourceQuery {
  sourceIds: string[];
  excludeSourceIds: string[];
}

export const SOURCE_FILTER_STORAGE_KEY = "fh_news_sources_v1";
/** Matches the API cap on repeated source_id / exclude_source_id values (REQ-FH-037). */
export const MAX_SOURCE_FILTER_VALUES = 20;

export const SOURCE_MODE_OPTIONS: { value: SourceMode; label: string }[] = [
  { value: "all", label: "All sources" },
  { value: "include", label: "Only selected" },
  { value: "exclude", label: "All except selected" },
];

export const NO_SOURCE_SELECTED_TEXT = "Select at least one source to show news.";

/**
 * REQ-FH-041: reader-facing source names, keyed by source_id. The API, query
 * parameters and localStorage keep using source_id; only the UI shows these names.
 */
export const SOURCE_DISPLAY_NAMES: Readonly<Record<string, string>> = {
  fed_press_rss: "Federal Reserve",
  ecb_press_rss: "ECB",
  bis_press_rss: "BIS",
  cnbc_markets_rss: "CNBC",
  marketwatch_top_rss: "MarketWatch",
  wsj_markets_rss: "WSJ",
  ft_markets_rss: "Financial Times",
  investinglive_rss: "InvestingLive",
  scmp_business_rss: "SCMP",
  eodhd_news: "EODHD News",
  sina_7x24: "Sina Finance 7x24",
  hacker_news: "Hacker News",
  zhihu_open: "Zhihu",
};

/** Display name for a source, or the raw source_id when it is not mapped. */
export function sourceDisplayName(id: string): string {
  return Object.prototype.hasOwnProperty.call(SOURCE_DISPLAY_NAMES, id) ? SOURCE_DISPLAY_NAMES[id] : id;
}

/** Sort source IDs by display name (case-insensitive), then by ID for ties. */
export function sortSourcesByName(ids: Iterable<string>): string[] {
  return [...ids].sort((a, b) => {
    const byName = sourceDisplayName(a).localeCompare(sourceDisplayName(b), "en", { sensitivity: "base" });
    return byName !== 0 ? byName : a.localeCompare(b);
  });
}

/** True when a lower-cased keyword matches the source's ID or display name. */
export function sourceMatchesKeyword(id: string, lowerKeyword: string): boolean {
  return id.toLowerCase().includes(lowerKeyword) || sourceDisplayName(id).toLowerCase().includes(lowerKeyword);
}

/** Label of the Sources dropdown button for the current choice. */
export function sourceFilterSummary(filter: Pick<SourceFilter, "mode" | "selected">): string {
  const n = Math.min(filter.selected.length, MAX_SOURCE_FILTER_VALUES);
  if (filter.mode === "include") return `Only ${n} selected`;
  if (filter.mode === "exclude") return `All except ${n}`;
  return "All sources";
}

const TIERS: readonly string[] = ["T1_OFFICIAL", "T2_MEDIA", "T3_SOCIAL"];

export function defaultSourceFilter(): SourceFilter {
  return { mode: "all", selected: [], knownSources: {} };
}

/** Query parameters for the filter, or null when nothing should be requested. */
export function sourceQuery(filter: SourceFilter): SourceQuery | null {
  const ids = filter.selected.slice(0, MAX_SOURCE_FILTER_VALUES);
  if (filter.mode === "include") {
    return ids.length ? { sourceIds: ids, excludeSourceIds: [] } : null;
  }
  if (filter.mode === "exclude") {
    return { sourceIds: [], excludeSourceIds: ids };
  }
  return { sourceIds: [], excludeSourceIds: [] };
}

export function toggleSource(selected: readonly string[], id: string): string[] {
  if (selected.includes(id)) return selected.filter((s) => s !== id);
  if (selected.length >= MAX_SOURCE_FILTER_VALUES) return [...selected];
  return [...selected, id];
}

export function tierShortLabel(tier: string | undefined): string {
  if (tier === "T1_OFFICIAL") return "T1";
  if (tier === "T2_MEDIA") return "T2";
  if (tier === "T3_SOCIAL") return "T3";
  return "";
}

export function loadSourceFilter(storage: Pick<Storage, "getItem"> | null): SourceFilter {
  const fallback = defaultSourceFilter();
  if (!storage) return fallback;
  let parsed: unknown;
  try {
    const raw = storage.getItem(SOURCE_FILTER_STORAGE_KEY);
    if (!raw) return fallback;
    parsed = JSON.parse(raw);
  } catch {
    return fallback;
  }
  if (!parsed || typeof parsed !== "object") return fallback;
  const obj = parsed as Record<string, unknown>;
  const mode: SourceMode = obj.mode === "include" || obj.mode === "exclude" ? obj.mode : "all";
  const selected = Array.isArray(obj.selected)
    ? [...new Set(obj.selected.filter((s): s is string => typeof s === "string" && s.trim() !== ""))].slice(
        0,
        MAX_SOURCE_FILTER_VALUES
      )
    : [];
  const knownSources: Record<string, CredibilityTier> = {};
  if (obj.knownSources && typeof obj.knownSources === "object") {
    for (const [id, tier] of Object.entries(obj.knownSources as Record<string, unknown>)) {
      if (typeof tier === "string" && TIERS.includes(tier)) knownSources[id] = tier as CredibilityTier;
    }
  }
  return { mode, selected, knownSources };
}

export function saveSourceFilter(storage: Pick<Storage, "setItem"> | null, filter: SourceFilter): void {
  if (!storage) return;
  try {
    storage.setItem(SOURCE_FILTER_STORAGE_KEY, JSON.stringify(filter));
  } catch {
    // Storage full or disabled: the filter still works for this session.
  }
}
