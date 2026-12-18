# M5 Plan: Frontend Clean-up, Paginated News, Watchlist Layout

> On-demand design note for proposed requirements REQ-FH-028..031. Does not override `spec/requirements.yaml`.
> Status: drafted 2026-12-18 from the owner request; awaiting approval.

## 1. Copy clean-up (REQ-FH-028)

Remove:

| Where | Text |
|---|---|
| `NewsHubView.vue` hero | "Intelligence Hub" pill and the "Aggregates T1 official sources..." paragraph (the topbar already shows the page title) |
| `WatchlistView.vue` hero | "Watchlist" pill and the "Track the latest prices..." paragraph |
| `BeginnerDashboard.vue` | "Click 'Run analysis' for a guarded narrative..." help paragraph |
| `backend/api/view_models.py` | plain_summary sentence "Showing N plain-language health card(s) and M credibility-tagged news item(s)." |
| `WatchlistView.vue` focus section | meta line "Last 72 h · relevance ≥ 0.05 · no AI used" and "(relevance 0.12)" per item |
| `WatchlistView.vue` cards | plain_summary paragraph (price and change are already on the card) |

Shorten empty states to one sentence (for example "No news yet. Click Refresh now.").

Keep: risk disclaimer footer (REQ-FH-004), T1/T2/T3 badges (REQ-FH-010), Focus matched symbol and terms (REQ-FH-024), errors, 401 notice, fail-closed reasons.

## 2. News feed component (REQ-FH-029)

- New `frontend/src/components/NewsFeedList.vue`: props `items`, optional `showSymbols`; renders badge, source, time, title link, snippet, symbol tags.
- Pager: previous / next, "Page X of Y", page-size select 5-10 (default 5, saved in `localStorage` key `fh_news_page_size_v1`).
- Pure helpers in `frontend/src/utils/pagination.ts` (`clampPageSize`, `pageCount`, `pageSlice`), unit-tested with Vitest.
- Used by News Hub, Beginner View and Pro View related intelligence.

## 3. Watchlist layout (REQ-FH-030)

- Order: search, instrument cards, focus section.
- Focus section: window of 5 over the Focus candidates; Refresh advances by 5 and wraps (`rotateWindow` in `pagination.ts`).
- Candidates come from REQ-FH-024 (at most 10). Larger pools need a superseding requirement.

## 4. Price chart (REQ-FH-031)

Today (`ProDashboard.vue`): one `<polyline>` in a 600x120 viewBox, no axes, no dates, no hover; only "Min / Max" in the header.

- Price axis on the right: 4-6 gridlines at "nice" values (steps of 1, 2, 2.5 or 5 x 10^n) covering min and max; labels with 2 decimals, fewer for large prices.
- Time axis at the bottom: 4-6 UTC date labels at evenly spaced bars, always first and last.
- Latest close: dot plus value label at the right edge.
- Tooltip: crosshair and box with date and adjusted close of the nearest bar on mouse hover; the chart is focusable and left/right arrows move between bars.
- Text alternative: "<symbol> adjusted close from <first date> to <last date>: low X, high Y, latest Z".
- Pure helpers in `frontend/src/utils/chartScale.ts` (`niceTicks`, `dateTickIndices`, `nearestIndex`), Vitest-tested. No chart library.
- Not included (could be follow-ups): range buttons (1M / 3M / 1Y), SMA-20 overlay, candlesticks, volume bars.

## 5. Tooling

- Add Vitest as a frontend dev dependency with `npm test`; CI (`.github/workflows/governance-gate.yml`) runs it next to the build.
- Python check `tests/offline/unit/test_frontend_copy.py` scans `frontend/src` for removed strings and component wiring, so the gate covers REQ-FH-028..030 without Node.

## 6. Open questions

1. Is the removal list in section 1 right? Anything else to remove, or anything to keep?
2. Default page size 5, or 10?
3. Focus candidates: keep the REQ-FH-024 cap of 10 (two rotation windows), or raise it (for example 30) with a superseding requirement?
4. OK to add Vitest as a dev dependency?
5. Chart: is axes + latest marker + tooltip enough, or should range buttons (1M / 3M / 1Y) or an SMA-20 overlay be part of REQ-FH-031?
6. Also remove the Pro View hero sentence "Full OHLCV history, local technical indicators..." under REQ-FH-028?
