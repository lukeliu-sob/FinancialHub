// Scale helpers and duration options for the Pro View price chart (REQ-FH-033, superseding REQ-FH-031).
// Pure functions, no chart library.

const NICE_FRACTIONS = [1, 2, 2.5, 5, 10];
export const MIN_TICKS = 4;
export const MAX_TICKS = 6;

function clean(value: number): number {
  return Number.parseFloat(value.toPrecision(12));
}

/** Smallest "nice" step (1, 2, 2.5 or 5 x 10^n) that is >= raw. */
export function niceStep(raw: number): number {
  if (!(raw > 0) || !Number.isFinite(raw)) return 1;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const normalized = raw / magnitude;
  const fraction = NICE_FRACTIONS.find((f) => f >= normalized - 1e-9) ?? 10;
  return clean(fraction * magnitude);
}

function nextNiceStep(step: number): number {
  return niceStep(step * 1.000001 + Number.EPSILON);
}

/**
 * 4 to 6 evenly spaced rounded price ticks with first <= min and last >= max.
 * A flat series (min == max) is padded so the line sits inside the axis.
 */
export function niceTicks(min: number, max: number): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  let lo = Math.min(min, max);
  let hi = Math.max(min, max);
  if (hi === lo) {
    const pad = Math.abs(lo) * 0.01 || 1;
    lo -= pad;
    hi += pad;
  }
  let step = niceStep((hi - lo) / (MIN_TICKS - 1 + 1));
  let start = 0;
  let count = 0;
  for (let guard = 0; guard < 50; guard += 1) {
    start = Math.floor(lo / step + 1e-9) * step;
    const end = Math.ceil(hi / step - 1e-9) * step;
    count = Math.round((end - start) / step) + 1;
    if (count <= MAX_TICKS) break;
    step = nextNiceStep(step);
  }
  count = Math.max(count, MIN_TICKS);
  return Array.from({ length: count }, (_, i) => clean(start + i * step));
}

/** Decimals needed to print every tick of a step exactly (capped at 4). */
export function tickDecimals(ticks: readonly number[]): number {
  if (ticks.length < 2) return 2;
  const step = clean(ticks[1] - ticks[0]);
  const text = String(step);
  const dot = text.indexOf(".");
  return dot === -1 ? 0 : Math.min(4, text.length - dot - 1);
}

/**
 * Bar indices that get a date label: 4 to 6 evenly spaced indices including the first and last bar.
 * With fewer than 4 bars every bar is labelled (there are not 4 distinct dates to show).
 */
export function dateTickIndices(barCount: number, target: number = 5): number[] {
  if (barCount <= 0) return [];
  if (barCount < MIN_TICKS) return Array.from({ length: barCount }, (_, i) => i);
  const count = Math.min(barCount, Math.min(MAX_TICKS, Math.max(MIN_TICKS, target)));
  const out = new Set<number>();
  for (let i = 0; i < count; i += 1) {
    out.add(Math.round((i * (barCount - 1)) / (count - 1)));
  }
  return [...out].sort((a, b) => a - b);
}

/** Bar index nearest to x within a plot of the given width (both edges clamp). */
export function nearestIndex(x: number, plotWidth: number, barCount: number): number {
  if (barCount <= 1 || !(plotWidth > 0) || !Number.isFinite(x)) return 0;
  const idx = Math.round((x / plotWidth) * (barCount - 1));
  return Math.min(barCount - 1, Math.max(0, idx));
}

/** Linear map of a value from [domainMin, domainMax] to [rangeMin, rangeMax]. */
export function scaleLinear(value: number, domainMin: number, domainMax: number, rangeMin: number, rangeMax: number): number {
  const span = domainMax - domainMin || 1;
  return rangeMin + ((value - domainMin) / span) * (rangeMax - rangeMin);
}

// ---------------------------------------------------------------- duration selector (REQ-FH-033)

export type DurationKey = "1M" | "3M" | "6M" | "1Y" | "3Y";

export const DURATION_DAYS: Readonly<Record<DurationKey, number>> = {
  "1M": 30,
  "3M": 90,
  "6M": 180,
  "1Y": 365,
  "3Y": 1095,
};

export const DURATION_KEYS = Object.keys(DURATION_DAYS) as DurationKey[];

/** Server default window: 400 days (shown as 1Y) for INDEX and FUTURE, 90 days (3M) otherwise. */
export function defaultDuration(assetClass: string | null | undefined): DurationKey {
  return assetClass === "INDEX" || assetClass === "FUTURE" ? "1Y" : "3M";
}

/** start_date (YYYY-MM-DD, UTC) for a duration ending on `today` (UTC). */
export function durationStartDate(key: DurationKey, today: Date = new Date()): string {
  const end = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate());
  return new Date(end - DURATION_DAYS[key] * 86_400_000).toISOString().slice(0, 10);
}
