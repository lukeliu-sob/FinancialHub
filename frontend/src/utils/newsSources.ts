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
