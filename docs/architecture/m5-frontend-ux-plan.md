# M5 Plan: Frontend Clean-up, Paginated News, Watchlist Layout

> On-demand design note for requirements REQ-FH-028..030 and REQ-FH-033 (REQ-FH-031 superseded by 033; REQ-FH-032 suspended). Does not override `spec/requirements.yaml`.
> Status: REQ-FH-028..031 approved by the project owner and **implemented** on 2026-12-18. Open questions in section 6 were not answered; the implementation follows the approved text (default page size 5, Focus cap 10 from REQ-FH-024, Vitest added, no chart range buttons, Pro View hero sentence kept).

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
- Not included (could be follow-ups): SMA-20 overlay, candlesticks, volume bars.

### 4.1 Duration selector (REQ-FH-033, approved and implemented 2026-12-18, supersedes REQ-FH-031)

- Buttons 1M / 3M / 6M / 1Y / 3Y above the chart = 30 / 90 / 180 / 365 / 1,095 days ending today (UTC).
- Initial selection matches the server default window: 1Y for INDEX and FUTURE (400 days, REQ-FH-027), 3M otherwise (90 days).
- A click reloads the Pro View once with `GET /api/v1/market/{symbol}?mode=pro&start_date=...` (the route already takes `start_date`; `fetchMarketView` gains an optional `startDate`). Read-Through Persistence caches the longer history after the first fetch.
- Chart, indicator cards and recent-bars table all follow the selected period.
- Empty period: "No price data for this period."
- Also fixes the REQ-FH-031 fit criterion for fewer than 4 bars (every bar labeled).
- REQ-FH-031 is now `deprecated` with `superseded_by: REQ-FH-033`; its trace-matrix rows moved to REQ-FH-033.
- Implementation: `DURATION_DAYS`, `defaultDuration`, `durationStartDate` in `chartScale.ts`; `fetchMarketView(..., { startDate })`; `proDuration` in `App.vue` (reset to the default when the symbol or mode changes); the Pro View response carries `asset_class`.

## 5. Tooling

- Add Vitest as a frontend dev dependency with `npm test`; CI (`.github/workflows/governance-gate.yml`) runs it next to the build.
- Python check `tests/offline/unit/test_frontend_copy.py` scans `frontend/src` for removed strings and component wiring, so the gate covers REQ-FH-028..030 without Node.

## 6. Implementation note (2026-12-18)

- REQ-FH-031 fit criterion lists "4 to 6 date labels ... for 2 bars". Two bars only have two dates, so `dateTickIndices` labels every bar when there are fewer than 4 (tested). The owner may want to correct the fit criterion with a superseding entry.
- Focus rotation shows the remainder window without wrap-around fill (7 candidates: 1-5, then 6-7, then 1-5).

## 7. Open questions

1. Is the removal list in section 1 right? Anything else to remove, or anything to keep?
2. Default page size 5, or 10?
3. Focus candidates: keep the REQ-FH-024 cap of 10 (two rotation windows), or raise it (for example 30) with a superseding requirement?
4. OK to add Vitest as a dev dependency?
5. Chart: is axes + latest marker + tooltip enough, or should range buttons (1M / 3M / 1Y) or an SMA-20 overlay be part of REQ-FH-031?
6. Also remove the Pro View hero sentence "Full OHLCV history, local technical indicators..." under REQ-FH-028?

## 8. Product profile (REQ-FH-032, suspended 2026-12-18)

> Suspended by the owner before approval: no realistic source for full company descriptions. The unapproved draft was withdrawn from `spec/requirements.yaml` (a never-approved entry cannot be `deprecated`); the ID REQ-FH-032 is not reused. This section keeps the design and the source check for reference; a future request needs a new entry.

Owner request: product cards need a short description so similar codes can be told apart.

Example profile lines:

| Card | Name | Profile line |
|---|---|---|
| `000001.SHG` | SSE Composite Index | Index · SSE · CNY |
| `000001.SHE` | Ping An Bank Co Ltd | Stock · SZSE · CNY |
| `AAPL.US` | Apple Inc | Stock · NASDAQ · USD · Electronic Computers |
| `NQ.CME` | Nasdaq-100 E-mini Futures (Main Continuous) | Futures · CME · USD; "Futures contract on the Nasdaq-100 index, following the front quarterly contract." |

Sources checked on 2026-12-18:

| Source | Result |
|---|---|
| EODHD `fundamentals` (General.Description, Sector, Industry) | 403 on the project plan |
| SEC EDGAR `submissions/CIK…json` | 200; `sicDescription` (industry), US issuers only |
| Wikidata query service (English short descriptions) | 403 for an anonymous client; it asks for a contact address in the User-Agent |
| AKShare company profiles (CN/HK) | Chinese text only |

Design: new catalog columns `industry`, `description`, `profile_source`, `profile_fetched_at` (UTC). The worker fills SEC industry for Watchlist NASDAQ equities (30-day cache, SEC ticker map downloaded at most daily). A static table in code gives descriptions for `NDX.INDX`, `IXIC.INDX` and `NQ.CME`. Search, watchlist and market-view responses return a `profile` object read from the catalog only.

Open: a one-sentence business description for every company needs one of:

1. EODHD plan with Fundamentals (paid; English descriptions for US, HK and CN).
2. Wikidata with a contact address in the User-Agent that the owner chooses (free; good for large companies, gaps for small ones).
3. Leave it at the profile line.

A local-LLM-written description is not proposed: it would be ungrounded text about a company (REQ-FH-003 guardrails).
