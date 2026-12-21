import { describe, expect, it } from "vitest";
import {
  MAX_SOURCE_FILTER_VALUES,
  SOURCE_FILTER_STORAGE_KEY,
  defaultSourceFilter,
  loadSourceFilter,
  saveSourceFilter,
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
