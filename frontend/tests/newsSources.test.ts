import { describe, expect, it } from "vitest";
import {
  MAX_SOURCE_FILTER_VALUES,
  SOURCE_FILTER_STORAGE_KEY,
  defaultSourceFilter,
  loadSourceFilter,
  SOURCE_DISPLAY_NAMES,
  saveSourceFilter,
  sortSourcesByName,
  sourceDisplayName,
  sourceFilterSummary,
  sourceMatchesKeyword,
  sourceQuery,
  tierShortLabel,
  toggleSource,
  type SourceFilter,
} from "../src/utils/newsSources";

function memoryStorage() {
  const data = new Map<string, string>();
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    data,
  };
}

describe("REQ-FH-038 source query mapping", () => {
  it("All sources sends no source parameters", () => {
    expect(sourceQuery({ ...defaultSourceFilter(), selected: ["a"] })).toEqual({ sourceIds: [], excludeSourceIds: [] });
  });

  it("Only selected sends source_id values", () => {
    expect(sourceQuery({ mode: "include", selected: ["a", "b"], knownSources: {} })).toEqual({
      sourceIds: ["a", "b"],
      excludeSourceIds: [],
    });
  });

  it("All except selected sends exclude_source_id values", () => {
    expect(sourceQuery({ mode: "exclude", selected: ["hacker_news"], knownSources: {} })).toEqual({
      sourceIds: [],
      excludeSourceIds: ["hacker_news"],
    });
    expect(sourceQuery({ mode: "exclude", selected: [], knownSources: {} })).toEqual({ sourceIds: [], excludeSourceIds: [] });
  });

  it("Only selected with nothing checked makes no request", () => {
    expect(sourceQuery({ mode: "include", selected: [], knownSources: {} })).toBeNull();
  });

  it("toggles and caps the selection at the API limit", () => {
    expect(toggleSource(["a"], "b")).toEqual(["a", "b"]);
    expect(toggleSource(["a", "b"], "a")).toEqual(["b"]);
    const full = Array.from({ length: MAX_SOURCE_FILTER_VALUES }, (_, i) => `s${i}`);
    expect(toggleSource(full, "extra")).toEqual(full);
    expect(sourceQuery({ mode: "include", selected: [...full, "extra"], knownSources: {} })?.sourceIds).toHaveLength(MAX_SOURCE_FILTER_VALUES);
  });

  it("labels tiers", () => {
    expect([tierShortLabel("T1_OFFICIAL"), tierShortLabel("T2_MEDIA"), tierShortLabel("T3_SOCIAL"), tierShortLabel(undefined)]).toEqual(["T1", "T2", "T3", ""]);
  });
});

describe("REQ-FH-038 saved choice", () => {
  it("restores the saved mode, selection and known sources after reload", () => {
    const storage = memoryStorage();
    const filter: SourceFilter = {
      mode: "exclude",
      selected: ["hacker_news", "zhihu_open"],
      knownSources: { hacker_news: "T3_SOCIAL", fed_press_rss: "T1_OFFICIAL" },
    };
    saveSourceFilter(storage, filter);
    expect(storage.data.has(SOURCE_FILTER_STORAGE_KEY)).toBe(true);
    expect(loadSourceFilter(storage)).toEqual(filter);
  });

  it("falls back to All sources for missing or corrupt data", () => {
    const storage = memoryStorage();
    expect(loadSourceFilter(storage)).toEqual(defaultSourceFilter());
    storage.setItem(SOURCE_FILTER_STORAGE_KEY, "{not json");
    expect(loadSourceFilter(storage)).toEqual(defaultSourceFilter());
    storage.setItem(SOURCE_FILTER_STORAGE_KEY, JSON.stringify({ mode: "bogus", selected: [1, "a", "a"], knownSources: { a: "T9" } }));
    expect(loadSourceFilter(storage)).toEqual({ mode: "all", selected: ["a"], knownSources: {} });
    expect(loadSourceFilter(null)).toEqual(defaultSourceFilter());
  });
});

describe("REQ-FH-041 source display names", () => {
  it("maps known source IDs to reader-facing names", () => {
    expect(sourceDisplayName("cnbc_markets_rss")).toBe("CNBC");
    expect(sourceDisplayName("fed_press_rss")).toBe("Federal Reserve");
    expect(sourceDisplayName("ft_markets_rss")).toBe("Financial Times");
    expect(sourceDisplayName("zhihu_open")).toBe("Zhihu");
    for (const [id, name] of Object.entries(SOURCE_DISPLAY_NAMES)) {
      expect(name.trim()).not.toBe("");
      expect(name).not.toBe(id);
    }
  });

  it("falls back to the raw source_id for an unmapped source", () => {
    expect(sourceDisplayName("brand_new_rss")).toBe("brand_new_rss");
    expect(sourceDisplayName("toString")).toBe("toString");
  });

  it("sorts checkboxes by display name, not by ID", () => {
    expect(sortSourcesByName(["zhihu_open", "cnbc_markets_rss", "bis_press_rss", "fed_press_rss", "unknown_x"])).toEqual([
      "bis_press_rss",
      "cnbc_markets_rss",
      "fed_press_rss",
      "unknown_x",
      "zhihu_open",
    ]);
  });

  it("keyword search matches the display name or the ID", () => {
    expect(sourceMatchesKeyword("ft_markets_rss", "financial")).toBe(true);
    expect(sourceMatchesKeyword("ft_markets_rss", "ft_markets")).toBe(true);
    expect(sourceMatchesKeyword("ft_markets_rss", "cnbc")).toBe(false);
  });
});

describe("REQ-FH-041 Sources dropdown label", () => {
  it("summarises each mode and selection count", () => {
    expect(sourceFilterSummary({ mode: "all", selected: ["a", "b"] })).toBe("All sources");
    expect(sourceFilterSummary({ mode: "include", selected: ["a", "b", "c"] })).toBe("Only 3 selected");
    expect(sourceFilterSummary({ mode: "include", selected: [] })).toBe("Only 0 selected");
    expect(sourceFilterSummary({ mode: "exclude", selected: ["hacker_news", "zhihu_open"] })).toBe("All except 2");
  });

  it("leaves the query mapping unchanged", () => {
    const filter: SourceFilter = { mode: "exclude", selected: ["hacker_news"], knownSources: {} };
    expect(sourceQuery(filter)).toEqual({ sourceIds: [], excludeSourceIds: ["hacker_news"] });
  });
});
