// Search box decisions and Search page paging (REQ-FH-035). Pure functions, no API calls.

export const SEARCH_PAGE_SIZE = 20;
export const SEARCH_MAX_OFFSET = 980; // REQ-FH-034
export const CANONICAL_RE = /^[A-Z0-9][A-Z0-9-]{0,14}\.[A-Z]{2,6}$/;

export type SearchBoxAction =
  | { kind: "open"; symbol: string }
  | { kind: "search"; query: string }
  | { kind: "none" };

/**
 * What the topbar search box does on Enter or the Search button:
 * - Search button: always the Search page.
 * - Enter after moving to a suggestion with the arrow keys: open that suggestion.
 * - Enter on a complete Canonical Symbol: open it directly.
 * - Any other Enter: the Search page.
 */
export function searchBoxAction(input: {
  trigger: "enter" | "button";
  query: string;
  navigatedSymbol: string | null;
}): SearchBoxAction {
  const text = input.query.trim();
  if (input.trigger === "enter" && input.navigatedSymbol) {
    return { kind: "open", symbol: input.navigatedSymbol };
  }
  if (!text) return { kind: "none" };
  const upper = text.toUpperCase();
  if (input.trigger === "enter" && CANONICAL_RE.test(upper)) {
    return { kind: "open", symbol: upper };
  }
  return { kind: "search", query: text };
}

/** API offset for a 1-based page, capped at the REQ-FH-034 maximum. */
export function searchOffset(page: number): number {
  const p = Number.isFinite(page) ? Math.max(1, Math.floor(page)) : 1;
  return Math.min(SEARCH_MAX_OFFSET, (p - 1) * SEARCH_PAGE_SIZE);
}

/** Pages reachable for a total; browsing stops at 1,000 matches. */
export function searchPageCount(total: number): number {
  const reachable = Math.min(Math.max(0, total), SEARCH_MAX_OFFSET + SEARCH_PAGE_SIZE);
  return Math.max(1, Math.ceil(reachable / SEARCH_PAGE_SIZE));
}
