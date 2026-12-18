// Client-side paging for news lists (REQ-FH-029) and Focus Item rotation (REQ-FH-030).
// Pure functions: no API calls, so paging never triggers a request.

export const PAGE_SIZE_MIN = 5;
export const PAGE_SIZE_MAX = 10;
export const PAGE_SIZE_DEFAULT = 5;
export const PAGE_SIZE_STORAGE_KEY = "fh_news_page_size_v1";
export const FOCUS_WINDOW_SIZE = 5;

/** Page size as an integer in 5..10; anything unparsable falls back to the default. */
export function clampPageSize(value: unknown): number {
  const n = typeof value === "string" ? Number.parseInt(value, 10) : Number(value);
  if (!Number.isFinite(n)) return PAGE_SIZE_DEFAULT;
  return Math.min(PAGE_SIZE_MAX, Math.max(PAGE_SIZE_MIN, Math.round(n)));
}

/** Number of pages; an empty list still has one (empty) page. */
export function pageCount(total: number, pageSize: number): number {
  return Math.max(1, Math.ceil(Math.max(0, total) / clampPageSize(pageSize)));
}

/** 1-based page clamped into 1..pageCount (used when the list shrinks). */
export function clampPage(page: number, total: number, pageSize: number): number {
  const last = pageCount(total, pageSize);
  if (!Number.isFinite(page)) return 1;
  return Math.min(last, Math.max(1, Math.floor(page)));
}

/** Items on a 1-based page, after clamping page and page size. */
export function pageSlice<T>(items: readonly T[], page: number, pageSize: number): T[] {
  const size = clampPageSize(pageSize);
  const p = clampPage(page, items.length, size);
  return items.slice((p - 1) * size, p * size);
}

/** Rotation is only possible with more candidates than fit in one window. */
export function canRotate(total: number, windowSize: number = FOCUS_WINDOW_SIZE): boolean {
  return total > windowSize;
}

/** Start of the next window: advance by windowSize, wrap to 0 after the last candidates. */
export function nextWindowStart(total: number, start: number, windowSize: number = FOCUS_WINDOW_SIZE): number {
  if (!canRotate(total, windowSize)) return 0;
  const next = start + windowSize;
  return next >= total ? 0 : next;
}

/** Candidates shown in the window starting at `start` (at most windowSize, no wrap-around fill). */
export function rotateWindow<T>(items: readonly T[], start: number, windowSize: number = FOCUS_WINDOW_SIZE): T[] {
  const s = start >= 0 && start < items.length ? start : 0;
  return items.slice(s, s + windowSize);
}
