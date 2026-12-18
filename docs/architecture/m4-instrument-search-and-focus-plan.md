# M4 Plan: English-Only, Instrument Search, Server Watchlist, Focus Items

> On-demand design note for proposed requirements REQ-FH-019..023. Does not override `spec/requirements.yaml`.
> Status: REQ-FH-019..023 approved by the project owner on 2026-12-17; M4.0-M4.2 **implemented**. M4.3 (REQ-FH-025..027) approved and **implemented** 2026-12-18.

## 0. Decisions from the 2026-12-17 brainstorm

| Topic | Owner decision |
|---|---|
| Market coverage | Cover NASDAQ completely first; design so HK and other markets can be added later. |
| Futures | Main continuous contracts are enough (no specific expiries). |
| Language | English only for code and docs; register it as an invariant and replace current texts. |
| News overload | Similarity-based "You may want to focus on" section in the Watchlist view. |
| Order | M4.0 English-only, M4.1 catalog + search + server watchlist, M4.2 focus items, M4.3 asset classes. |

## 1. English-only (REQ-FH-019, M4.0)

- `scripts/gate.py` gains a `[lang]` check: scan every tracked text file except `spec/archive/**` for CJK characters.
- Exemption: a line under `backend/providers/**` or `tests/**` with an inline `lang-exempt: <reason>` marker (AKShare field names, Chinese source fixture payloads).
- Implementation translates: Vue labels and placeholders, `frontend/src/services/apiClient.ts` error messages, `docs/architecture/dashboard-and-intelligence-refresh-plan.md`, `docs/roadmap.md`, `docs/research/data-sources-2026-12.md`.
- Runtime data (Intelligence Item `raw_text`, provider names) is not affected.

## 2. Instrument Catalog (REQ-FH-020, M4.1)

- New table `instruments`: `symbol` (Canonical Symbol, PK), `asset_class`, `listing_exchange`, `name_en`, `currency`, `instrument_type` (raw provider type), `active`, `last_synced_at` (UTC).
- `BaseCatalogSource` interface keyed by listing exchange; first implementation reads the EODHD US exchange symbol list and keeps rows with exchange `NASDAQ`.
- NASDAQ securities keep the existing `<CODE>.US` Canonical Symbol; `listing_exchange` records `NASDAQ`.
- Sync runs from the worker (when older than 24 h) and from a CLI command; it upserts and marks missing rows `active = false`. An empty source response raises instead of deactivating the catalog.
- Verified against a live response on 2026-12-17: the US list has 50,384 rows; 5,438 have `Exchange = NASDAQ` (Common Stock 3,469, ETF 1,173, Warrant 374, Unit 179, Preferred Stock 119, FUND 69, Notes 52, Mutual Fund 3; all USD). `NMFQS` (mutual fund quotation service, 25,096 rows) is excluded. Type mapping: Common/Preferred Stock -> `EQUITY`, ETF -> `ETF`, FUND/Mutual Fund -> `FUND`, Warrant/Unit/Notes -> `OTHER`.
- Load it once with `python -m backend.worker.catalog_sync`.
- Also loaded (2026-12-17), each through the same interface (`default_catalog_sources` in `backend/providers/catalog/sources.py`):

  | Listing exchange | EODHD list | Canonical suffix | Instruments | Notes |
  |---|---|---|---|---|
  | NASDAQ | `US` filtered to `Exchange = NASDAQ` | `.US` | 5,438 | |
  | HKEX | `HK` | `.HK` | 3,066 of 3,803 rows | Numeric codes normalized to 4+ digits (`700`, `0700`, `00700` -> `0700`); 630 short duplicates and 103 legacy `-OL` rows dropped |
  | SSE | `SHG` | `.SHG` | 2,921 | Includes 9 indices, e.g. `000001.SHG` SSE Composite |
  | SZSE | `SHE` | `.SHE` | 3,882 | `000001.SHE` is Ping An Bank, kept apart from `000001.SHG` |

  All names in these lists are English, so search stays ASCII-only (REQ-FH-019, REQ-FH-021).

## 3. Instrument search (REQ-FH-021, M4.1)

- `GET /api/v1/instruments/search?q=` served from the catalog only; no provider calls per keystroke.
- Ranking: exact code, code prefix, name word-prefix, name substring; ties by code; max 20.
- UI: one search box at the top of the app with debounced suggestions; each result has an Add to Watchlist button and opens the product view on click. It replaces typing `AAPL.US` by hand.

## 4. Server watchlist (REQ-FH-022, M4.1)

- Table `watchlist` (`symbol`, `added_at` UTC); routes GET, PUT `{symbol}`, DELETE `{symbol}`.
- Only active catalog instruments can be added; cap 200 entries (draft).
- Worker refreshes persisted Watchlist union `WORKER_WATCHLIST`.
- Frontend migration: if the server list is empty and `localStorage` has `fh_watchlist_v1`, upload it once, then stop using `localStorage` as the source of truth.

## 5. Focus Items (REQ-FH-023, superseded by REQ-FH-024; M4.2)

Deterministic, no LLM, explainable.

1. Candidate items: Intelligence Items published in the last 72 h.
2. Instrument profile: code plus English name with legal suffixes (Inc, Corp, Ltd, Holdings, Class A...) removed.
3. Score: 1.0 if `related_symbols` contains the instrument; otherwise TF-IDF cosine similarity (lowercased English word unigrams and bigrams, corpus = candidate window) between item title + text and the profile.
4. Keep the best-scoring instrument per item; drop scores below 0.25.
5. Collapse near-duplicates: 64-bit SimHash of the normalized title, Hamming distance at most 3; keep the highest-tier, earliest item and record the source count.
6. Order by score, then Credibility Tier, then newest `published_at`; show at most 10 with the matched symbol and matched terms.

Values: 72 h window, threshold 0.05 (REQ-FH-024; was 0.25 in REQ-FH-023), 10 items, 3-bit distance.
Known limit: Chinese-language items match only through `related_symbols`.

## 6. Asset classes (M4.3, REQ-FH-025..027 approved and implemented 2026-12-18)

- Glossary term `Asset Class` (proposed with REQ-FH-020). Glossary terms `Continuous Futures Contract` and `Roll Date` (spec/glossary.md).
- Data checked against live responses on 2026-12-18:

  | Instrument | Canonical Symbol | Source | Finding |
  |---|---|---|---|
  | NASDAQ-100 | `NDX.INDX` | EODHD `eod` | Daily bars returned |
  | NASDAQ Composite | `IXIC.INDX` | EODHD `eod` | Daily bars returned |
  | All indices | `<CODE>.INDX` | EODHD `exchange-symbol-list/INDX` | 1,659 rows, all Type `INDEX` |
  | Nasdaq-100 continuous futures | `NQ.CME` | AKShare `futures_foreign_hist(symbol="NQ")` (Sina) | 2,244 daily rows; volume always 0; no contract month; last row is the unfinished session |
  | Nasdaq-100 futures | — | EODHD | Not available: `NQ.COMM`, `NQ.CME` 404, no `COMM` exchange |

- **REQ-FH-025 (indices):** new `EODHDExchangeCatalogSource` configuration for list `INDX` (listing exchange `INDX`, suffix `.INDX`, Asset Class `INDEX`). OHLCV through the existing EODHD read-through path.
- **REQ-FH-026 (continuous futures):** static catalog source with one entry, `NQ.CME` (FUTURE, CME, USD). New AKShare futures Market Provider; the market store routes `.CME` symbols to it and everything else to EODHD. `adjusted_close = close`; a bar dated today (UTC) is not cached because it is still moving.
- **REQ-FH-027 (Beginner cards):** INDEX and FUTURE views show Price Trend, Price Volatility and Distance from 52-Week High (252 bars); no Momentum or Valuation card. FUTURE adds a Contract card: front quarterly contract (H, M, U, Z) and its Roll Date = third Friday of the contract month minus 8 days; the front contract is the first whose Roll Date is after the latest bar date. The response carries `asset_class`, and the Beginner dashboard shows it as a label.
- Implementation: `backend/core/futures.py` (roll calendar), `AKShareFuturesMarketProvider` and `ExchangeRoutingMarketProvider` in `backend/providers/market/registry.py` (`build_default_market_provider` is used by the API and the worker), `StaticCatalogSource` and `CONTINUOUS_FUTURES` in `backend/providers/catalog/sources.py`. The catalog sync CLI and the worker sync the static CME list even without an EODHD key. `GET /api/v1/market/{symbol}` loads 400 calendar days by default for INDEX and FUTURE so the 52-week card has 252 bars.
- Known limits: the Sina continuous series is not back-adjusted and may roll on a different day than the CME calendar shown on the Contract card; volume is not available for the futures series.

## 7. Open questions

1. Does "complete NASDAQ" include ETFs, funds and preferred shares listed on NASDAQ, or common stocks only? Draft: everything NASDAQ lists.
2. Should M4.3 start with NASDAQ indices and Nasdaq-100 futures as assumed above? Drafted that way in REQ-FH-025..027; still open: load the whole EODHD INDX list (1,659 indices, drafted) or only NASDAQ indices, and whether more continuous futures (ES, YM, CL, GC) belong in the static list now.
3. Label text: "You may want to focus on" (draft) or another wording?

## 8. Implementation findings (2026-12-17)

1. **Focus Item threshold calibration (resolved by REQ-FH-024, see section 9).** With the approved formula, an item tagged with a Watchlist symbol scores 1.0, but untagged items rarely reach 0.25 because the profile is short (code + name) and the item text is long:
   - Synthetic check: "Tesla deliveries beat estimates" (short text) 0.265; "Nvidia halts AI chip shipments to China" plus one paragraph 0.166; a market wrap mentioning Apple once 0.115-0.127.
   - Local database (74 items, 7-symbol sample Watchlist): all 17 items that passed were symbol-tagged; the best untagged score was 0.06.
   - In practice the section is driven by source tags (mostly EODHD News). Options for a follow-up requirement: lower the threshold (for example 0.12), score against the title plus the first sentence only, or replace cosine with profile-term coverage. Each needs a new or superseding requirement.
2. **Search ties.** Ties inside a rank tier are broken by code (as specified), so "micro" lists ALGM, AMD and HOLO before MSFT. A popularity or market-cap tie-breaker would need a new requirement and a data source.
3. **Watchlist scope.** Resolved: HKEX, SSE and SZSE are now in the catalog, so HK and A-share symbols can be added to the server Watchlist.
4. **Secret in logs (fixed).** httpx logs full request URLs at INFO, including `api_token`. Both worker entry points now set the `httpx` and `httpcore` loggers to WARNING (regression test in `tests/offline/unit/test_instrument_catalog.py`).

## 9. Focus threshold evaluation (2026-12-17)

Method (offline, nothing persisted): 50 recent EODHD News articles each for 16 Watchlist symbols (AAPL, NVDA, MSFT, TSLA, AMZN, GOOGL, META, NFLX, AMD, INTC, COST, PEP, JPM, 0700.HK, 9988.HK, 600519.SHG) and 8 non-Watchlist companies (XOM, KO, PFE, WMT, BA, DIS, NKE, CVX), plus untagged local macro items: 1,012 unique items, 679 tagged with a Watchlist symbol, 315 whose headline names that company. EODHD symbol tags were hidden from the scorer and used as labels. "Precision" = shown items whose chosen symbol is among the item's tags; "headline recall" = share of headline-naming items shown.

| Threshold (current formula) | Shown | Precision | Recall (all tagged) | Headline recall |
|---|---|---|---|---|
| 0.02 | 540 | 0.88 | 0.70 | 0.97 |
| 0.04 | 470 | 0.92 | 0.63 | 0.97 |
| **0.05** | 427 | **0.94** | 0.59 | **0.94** |
| 0.08 | 338 | 0.97 | 0.48 | 0.83 |
| 0.12 | 217 | 0.98 | 0.31 | 0.59 |
| 0.25 (REQ-FH-023) | 44 | 1.00 | 0.06 | 0.14 |

Variants also tried: title + first sentence (cosine) and title only (cosine) peak at similar F1 but are more threshold-sensitive; idf-weighted profile-term coverage is stable between 0.05 and 0.25 (precision 0.92-0.95, headline recall 0.97-0.99) but loses body-only mentions (recall 0.52). Keeping the approved formula and lowering the threshold to 0.05 gives the best F1 (0.73) with the smallest change, adopted as REQ-FH-024 (approved and implemented 2026-12-17), superseding REQ-FH-023.

Remaining false positives at 0.05 (24 of 427): multi-company market wraps where another mentioned Watchlist company wins, and tickers that are ordinary words (`COST` matches "cost", `META` matches "meta"). The labels are noisy too: some EODHD tags have no textual link to the article.
