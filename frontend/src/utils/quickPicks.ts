/** REQ-FH-036: the Markets quick-pick bar lists only Watchlist symbols, never hard-coded defaults. */

export type WatchlistLoadState = "loading" | "loaded" | "failed";

export const QUICK_PICKS_EMPTY_HINT =
  "Your Watchlist is empty. Use the search box at the top to find a product and add it.";

export interface QuickPicksView {
  symbols: string[];
  showHint: boolean;
}

export function quickPicksView(state: WatchlistLoadState, watchlist: readonly string[]): QuickPicksView {
  if (watchlist.length) return { symbols: [...watchlist], showHint: false };
  if (state === "loading") return { symbols: [], showHint: false };
  return { symbols: [], showHint: true };
}
