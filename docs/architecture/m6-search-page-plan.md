# M6 Plan: Search Results Page

> On-demand design note for proposed requirements REQ-FH-034 (supersedes REQ-FH-021) and REQ-FH-035. Does not override `spec/requirements.yaml`.
> Status: REQ-FH-034 and REQ-FH-035 approved by the project owner and **implemented** on 2026-12-18; REQ-FH-021 is `deprecated` (superseded_by REQ-FH-034). Open questions were not answered; defaults used: Search button on the topbar box only, fixed 20 per page, no per-chip counts.

## 1. Problem

- The topbar search box only shows a 20-item dropdown (REQ-FH-021). Broad queries ("bank", "china", "nasdaq") match far more across about 17,000 catalog rows.
- Enter opens the first suggestion because it is highlighted automatically, so there is no way to "see all results".

## 2. Search API (REQ-FH-034, supersedes REQ-FH-021)

`GET /api/v1/instruments/search?q=<text>[&asset_class=EQUITY][&listing_exchange=HKEX][&offset=20][&limit=20]`

- New optional parameters: `asset_class` (Asset Class value), `listing_exchange` (NASDAQ, HKEX, SSE, SZSE, INDX, CME), `offset` (0-980).
- New response field `total` (matches after filters); `count` stays the size of this page.
- Unchanged: ranking tiers and tie-break, max 20 per page, catalog-only, ASCII 1-32 validation, 422 on bad input, auth and rate limiting.
- Without the new parameters the response is the same as REQ-FH-021 plus `total`, so the dropdown keeps working unchanged.

## 3. Search page (REQ-FH-035)

- New sidebar entry "Search" and new section `search` (`NavSection`).
- Topbar search box: a Search button next to the input. Decision table:

  | Action | Result |
  |---|---|
  | Click Search button | Search page for the query |
  | Enter, no arrow-key navigation yet | Search page for the query |
  | Arrow keys to a suggestion, then Enter | Open that product |
  | Click a suggestion | Open that product |
  | Enter on a complete code (e.g. `0700.HK`) | Open that product |

- Search page: query box with Search button, "N matches", chips for Asset Class (All, Stock, ETF, Fund, Index, Futures, Other) and exchange (All, NASDAQ, HKEX, SSE, SZSE, INDX, CME), results table (code, name, type, exchange, currency, Open, Add / Watching), pager with 20 per page.
- Requests only on submit, filter change (back to page 1) or page change; none per keystroke.
- Pure helpers in `frontend/src/utils/search.ts` (`searchBoxAction`, `searchOffset`, `searchPageCount`), tested in `frontend/tests/search.test.ts`.

## 4. Implementation note

- `InstrumentCatalog.search_page()` returns results and total; `search()` keeps returning the first unfiltered page for the dropdown and the Watchlist box.
- Valid `listing_exchange` values come from `LISTING_EXCHANGES` in `backend/providers/catalog/sources.py`; filter values are case-insensitive.
- The topbar box no longer pre-highlights the first suggestion, so Enter means "show all results" unless the user arrows to one; the Watchlist box keeps the old behaviour.

## 5. Open questions (unanswered at approval)

1. Should the Watchlist "Find a product to add" box also get the Search button, or only the topbar box (draft: topbar only)?
2. Fixed 20 results per page (the API maximum), or reuse the 5-10 selector from the news list?
3. Should the filter chips show per-filter counts (needs one extra count query per chip)? Draft: no.
