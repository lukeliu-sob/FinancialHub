import { describe, expect, it } from "vitest";
import {
  PAGE_SIZE_DEFAULT,
  canRotate,
  clampPage,
  clampPageSize,
  nextWindowStart,
  pageCount,
  pageSlice,
  rotateWindow,
} from "../src/utils/pagination";

const items = (n: number) => Array.from({ length: n }, (_, i) => i + 1);

describe("REQ-FH-029 news pagination", () => {
  it("clamps page size to 5..10 and defaults on bad input", () => {
    expect(clampPageSize(3)).toBe(5);
    expect(clampPageSize(12)).toBe(10);
    expect(clampPageSize(7)).toBe(7);
    expect(clampPageSize("8")).toBe(8);
    expect(clampPageSize("abc")).toBe(PAGE_SIZE_DEFAULT);
    expect(clampPageSize(null)).toBe(5);
    expect(PAGE_SIZE_DEFAULT).toBe(5);
  });

  it("handles an empty list as one empty page", () => {
    expect(pageCount(0, 5)).toBe(1);
    expect(pageSlice([], 1, 5)).toEqual([]);
    expect(pageSlice([], 3, 5)).toEqual([]);
  });

  it("splits exact multiples and remainders", () => {
    expect(pageCount(10, 5)).toBe(2);
    expect(pageSlice(items(10), 2, 5)).toEqual([6, 7, 8, 9, 10]);
    expect(pageCount(23, 10)).toBe(3);
    expect(pageSlice(items(23), 3, 10)).toEqual([21, 22, 23]);
    expect(pageSlice(items(23), 1, 7)).toEqual([1, 2, 3, 4, 5, 6, 7]);
  });

  it("applies the clamped page size when slicing", () => {
    expect(pageSlice(items(30), 1, 50)).toHaveLength(10);
    expect(pageSlice(items(30), 1, 1)).toHaveLength(5);
  });

  it("clamps to the last page when the list shrinks", () => {
    expect(clampPage(4, 30, 5)).toBe(4);
    expect(clampPage(4, 12, 5)).toBe(3);
    expect(pageSlice(items(12), 4, 5)).toEqual([11, 12]);
    expect(clampPage(0, 12, 5)).toBe(1);
    expect(clampPage(Number.NaN, 12, 5)).toBe(1);
  });
});

describe("REQ-FH-030 focus rotation", () => {
  it("0 candidates: nothing to show or rotate", () => {
    expect(rotateWindow([], 0)).toEqual([]);
    expect(canRotate(0)).toBe(false);
    expect(nextWindowStart(0, 0)).toBe(0);
  });

  it("3 and 5 candidates fit in one window and cannot rotate", () => {
    expect(rotateWindow(items(3), 0)).toEqual([1, 2, 3]);
    expect(canRotate(3)).toBe(false);
    expect(rotateWindow(items(5), 0)).toEqual([1, 2, 3, 4, 5]);
    expect(canRotate(5)).toBe(false);
    expect(nextWindowStart(5, 0)).toBe(0);
  });

  it("7 candidates: next 2, then wrap to the first 5", () => {
    expect(canRotate(7)).toBe(true);
    const second = nextWindowStart(7, 0);
    expect(second).toBe(5);
    expect(rotateWindow(items(7), second)).toEqual([6, 7]);
    const third = nextWindowStart(7, second);
    expect(third).toBe(0);
    expect(rotateWindow(items(7), third)).toEqual([1, 2, 3, 4, 5]);
  });

  it("10 candidates: two full windows that alternate", () => {
    expect(rotateWindow(items(10), 0)).toEqual([1, 2, 3, 4, 5]);
    expect(rotateWindow(items(10), nextWindowStart(10, 0))).toEqual([6, 7, 8, 9, 10]);
    expect(nextWindowStart(10, 5)).toBe(0);
  });

  it("an out-of-range start (list shrank) restarts at the first window", () => {
    expect(rotateWindow(items(4), 5)).toEqual([1, 2, 3, 4]);
  });
});
