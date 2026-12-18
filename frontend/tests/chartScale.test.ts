import { describe, expect, it } from "vitest";
import {
  DURATION_DAYS,
  DURATION_KEYS,
  dateTickIndices,
  defaultDuration,
  durationStartDate,
  nearestIndex,
  niceStep,
  niceTicks,
  scaleLinear,
  tickDecimals,
} from "../src/utils/chartScale";

function assertTicks(min: number, max: number) {
  const ticks = niceTicks(min, max);
  expect(ticks.length).toBeGreaterThanOrEqual(4);
  expect(ticks.length).toBeLessThanOrEqual(6);
  expect(ticks[0]).toBeLessThanOrEqual(min);
  expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(max);
  const step = ticks[1] - ticks[0];
  ticks.slice(1).forEach((t, i) => expect(t - ticks[i]).toBeCloseTo(step, 9));
  const fraction = step / 10 ** Math.floor(Math.log10(step));
  expect([1, 2, 2.5, 5, 10].some((f) => Math.abs(f - fraction) < 1e-9)).toBe(true);
  return ticks;
}

describe("REQ-FH-033 price ticks", () => {
  it("niceStep rounds up to 1, 2, 2.5 or 5 x 10^n", () => {
    expect(niceStep(0.3)).toBe(0.5);
    expect(niceStep(2.2)).toBe(2.5);
    expect(niceStep(180)).toBe(200);
    expect(niceStep(7)).toBe(10);
  });

  it("covers min and max with 4 to 6 rounded ticks", () => {
    expect(assertTicks(24491.31, 27724.25)).toEqual([24000, 25000, 26000, 27000, 28000]);
    assertTicks(170, 184.5);
    assertTicks(0.0123, 0.0189);
    assertTicks(99.5, 100.4);
    assertTicks(1, 1000);
  });

  it("pads a flat series and a single bar", () => {
    const flat = assertTicks(250, 250);
    expect(flat[0]).toBeLessThan(250);
    expect(flat[flat.length - 1]).toBeGreaterThan(250);
    assertTicks(0, 0);
  });

  it("returns no ticks for non-finite input", () => {
    expect(niceTicks(Number.NaN, 1)).toEqual([]);
  });

  it("prints just enough decimals", () => {
    expect(tickDecimals([24000, 25000])).toBe(0);
    expect(tickDecimals([7.5, 10])).toBe(1);
    expect(tickDecimals([0.012, 0.014])).toBe(3);
  });
});

describe("REQ-FH-033 date ticks", () => {
  it.each([10, 90, 400])("%i bars: 4 to 6 indices including first and last", (n) => {
    const idx = dateTickIndices(n);
    expect(idx.length).toBeGreaterThanOrEqual(4);
    expect(idx.length).toBeLessThanOrEqual(6);
    expect(idx[0]).toBe(0);
    expect(idx[idx.length - 1]).toBe(n - 1);
    expect(new Set(idx).size).toBe(idx.length);
  });

  it("labels every bar when there are fewer than 4", () => {
    expect(dateTickIndices(3)).toEqual([0, 1, 2]);
    expect(dateTickIndices(2)).toEqual([0, 1]);
    expect(dateTickIndices(1)).toEqual([0]);
    expect(dateTickIndices(0)).toEqual([]);
  });
});

describe("REQ-FH-033 nearest bar", () => {
  it("finds the nearest index and clamps both edges", () => {
    expect(nearestIndex(0, 500, 101)).toBe(0);
    expect(nearestIndex(-20, 500, 101)).toBe(0);
    expect(nearestIndex(500, 500, 101)).toBe(100);
    expect(nearestIndex(900, 500, 101)).toBe(100);
    expect(nearestIndex(251, 500, 101)).toBe(50);
    expect(nearestIndex(100, 500, 1)).toBe(0);
  });

  it("maps values linearly", () => {
    expect(scaleLinear(5, 0, 10, 100, 0)).toBe(50);
    expect(scaleLinear(3, 3, 3, 0, 10)).toBe(0);
  });
});

describe("REQ-FH-033 duration selector", () => {
  const today = new Date(Date.UTC(2026, 11, 18, 23, 30)); // late UTC evening still counts as 2026-12-18

  it("offers 1M, 3M, 6M, 1Y and 3Y in that order", () => {
    expect(DURATION_KEYS).toEqual(["1M", "3M", "6M", "1Y", "3Y"]);
    expect(Object.values(DURATION_DAYS)).toEqual([30, 90, 180, 365, 1095]);
  });

  it.each([
    ["1M", "2026-11-18"],
    ["3M", "2026-09-19"],
    ["6M", "2026-06-21"],
    ["1Y", "2025-12-18"],
    ["3Y", "2023-12-19"],
  ] as const)("%s starts on %s", (key, expected) => {
    expect(durationStartDate(key, today)).toBe(expected);
  });

  it("defaults to 1Y for INDEX and FUTURE and 3M otherwise", () => {
    expect(defaultDuration("INDEX")).toBe("1Y");
    expect(defaultDuration("FUTURE")).toBe("1Y");
    expect(defaultDuration("EQUITY")).toBe("3M");
    expect(defaultDuration(null)).toBe("3M");
  });
});
