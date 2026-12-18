import { describe, expect, it } from "vitest";
import { SEARCH_PAGE_SIZE, searchBoxAction, searchOffset, searchPageCount } from "../src/utils/search";

describe("REQ-FH-035 search box decision", () => {
  it("Search button always opens the Search page", () => {
    expect(searchBoxAction({ trigger: "button", query: " apple ", navigatedSymbol: null })).toEqual({ kind: "search", query: "apple" });
    expect(searchBoxAction({ trigger: "button", query: "0700.HK", navigatedSymbol: null })).toEqual({ kind: "search", query: "0700.HK" });
    expect(searchBoxAction({ trigger: "button", query: "apple", navigatedSymbol: "AAPL.US" })).toEqual({ kind: "search", query: "apple" });
  });

  it("Enter without arrow navigation opens the Search page", () => {
    expect(searchBoxAction({ trigger: "enter", query: "bank", navigatedSymbol: null })).toEqual({ kind: "search", query: "bank" });
  });

  it("Enter after choosing a suggestion with the arrow keys opens that product", () => {
    expect(searchBoxAction({ trigger: "enter", query: "apple", navigatedSymbol: "AAPL.US" })).toEqual({ kind: "open", symbol: "AAPL.US" });
  });

  it("Enter on a complete Canonical Symbol opens it directly", () => {
    expect(searchBoxAction({ trigger: "enter", query: "0700.hk", navigatedSymbol: null })).toEqual({ kind: "open", symbol: "0700.HK" });
    expect(searchBoxAction({ trigger: "enter", query: "NQ.CME", navigatedSymbol: null })).toEqual({ kind: "open", symbol: "NQ.CME" });
  });

  it("does nothing for an empty query", () => {
    expect(searchBoxAction({ trigger: "enter", query: "   ", navigatedSymbol: null })).toEqual({ kind: "none" });
    expect(searchBoxAction({ trigger: "button", query: "", navigatedSymbol: null })).toEqual({ kind: "none" });
  });
});

describe("REQ-FH-035 search paging", () => {
  it("maps pages to offsets of 20 and caps at 980", () => {
    expect(SEARCH_PAGE_SIZE).toBe(20);
    expect(searchOffset(1)).toBe(0);
    expect(searchOffset(2)).toBe(20);
    expect(searchOffset(50)).toBe(980);
    expect(searchOffset(80)).toBe(980);
    expect(searchOffset(0)).toBe(0);
    expect(searchOffset(Number.NaN)).toBe(0);
  });

  it("counts reachable pages", () => {
    expect(searchPageCount(0)).toBe(1);
    expect(searchPageCount(20)).toBe(1);
    expect(searchPageCount(21)).toBe(2);
    expect(searchPageCount(1000)).toBe(50);
    expect(searchPageCount(4000)).toBe(50);
  });
});
