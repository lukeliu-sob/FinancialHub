import { describe, expect, it } from "vitest";
import { QUICK_PICKS_EMPTY_HINT, quickPicksView } from "../src/utils/quickPicks";

describe("REQ-FH-036 quick picks", () => {
  it("shows no chips and no hint while the Watchlist is loading", () => {
    expect(quickPicksView("loading", [])).toEqual({ symbols: [], showHint: false });
  });

  it("shows only the hint for an empty or failed Watchlist", () => {
    expect(quickPicksView("loaded", [])).toEqual({ symbols: [], showHint: true });
    expect(quickPicksView("failed", [])).toEqual({ symbols: [], showHint: true });
    expect(QUICK_PICKS_EMPTY_HINT).toMatch(/search box/);
  });

  it("lists exactly the Watchlist in order", () => {
    const watchlist = ["MSFT.US", "0700.HK", "NQ.CME"];
    const view = quickPicksView("loaded", watchlist);
    expect(view).toEqual({ symbols: ["MSFT.US", "0700.HK", "NQ.CME"], showHint: false });
    expect(view.symbols).not.toBe(watchlist);
  });

  it("never falls back to hard-coded symbols", () => {
    for (const state of ["loading", "loaded", "failed"] as const) {
      expect(quickPicksView(state, []).symbols).toEqual([]);
    }
  });
});
