# M4 Plan: English-Only, Instrument Search, Server Watchlist, Focus Items

> On-demand design note for proposed requirements REQ-FH-019..023. Does not override `spec/requirements.yaml`.
> Status: REQ-FH-019..023 approved by the project owner on 2026-12-17; M4.0-M4.2 **implemented**. M4.3 not yet drafted.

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
- Next exchange: HKEX via the EODHD `HK` list, using the same interface.

## 3. Instrument search (REQ-FH-021, M4.1)

- `GET /api/v1/instruments/search?q=` served from the catalog only; no provider calls per keystroke.
- Ranking: exact code, code prefix, name word-prefix, name substring; ties by code; max 20.
- UI: one search box at the top of the app with debounced suggestions; each result has an Add to Watchlist button and opens the product view on click. It replaces typing `AAPL.US` by hand.

## 4. Server watchlist (REQ-FH-022, M4.1)

- Table `watchlist` (`symbol`, `added_at` UTC); routes GET, PUT `{symbol}`, DELETE `{symbol}`.
- Only active catalog instruments can be added; cap 200 entries (draft).
- Worker refreshes persisted Watchlist union `WORKER_WATCHLIST`.
- Frontend migration: if the server list is empty and `localStorage` has `fh_watchlist_v1`, upload it once, then stop using `localStorage` as the source of truth.

## 5. Focus Items (REQ-FH-023, M4.2)

Deterministic, no LLM, explainable.

1. Candidate items: Intelligence Items published in the last 72 h.
2. Instrument profile: code plus English name with legal suffixes (Inc, Corp, Ltd, Holdings, Class A...) removed.
3. Score: 1.0 if `related_symbols` contains the instrument; otherwise TF-IDF cosine similarity (lowercased English word unigrams and bigrams, corpus = candidate window) between item title + text and the profile.
4. Keep the best-scoring instrument per item; drop scores below 0.25.
5. Collapse near-duplicates: 64-bit SimHash of the normalized title, Hamming distance at most 3; keep the highest-tier, earliest item and record the source count.
6. Order by score, then Credibility Tier, then newest `published_at`; show at most 10 with the matched symbol and matched terms.

Draft values to confirm: 72 h window, 0.25 threshold, 10 items, 3-bit distance.
Known limit: Chinese-language items match only through `related_symbols`.

## 6. Asset classes (M4.3, requirements not yet drafted)

- Glossary term `Asset Class` (proposed with REQ-FH-020).
- First additions: NASDAQ indices (NASDAQ Composite, NASDAQ-100) and the Nasdaq-100 main continuous futures contract.
- Each asset class gets its own Beginner card (trend, volatility, distance from 52-week high; contract and roll date for futures) instead of company fundamentals.
- Requirements are drafted after M4.1 lands, so they can build on the implemented catalog.

## 7. Open questions

1. Does "complete NASDAQ" include ETFs, funds and preferred shares listed on NASDAQ, or common stocks only? Draft: everything NASDAQ lists.
2. Should M4.3 start with NASDAQ indices and Nasdaq-100 futures as assumed above?
3. Label text: "You may want to focus on" (draft) or another wording?

## 8. Implementation findings (2026-12-17)

1. **Focus Item threshold calibration (open).** With the approved formula, an item tagged with a Watchlist symbol scores 1.0, but untagged items rarely reach 0.25 because the profile is short (code + name) and the item text is long:
   - Synthetic check: "Tesla deliveries beat estimates" (short text) 0.265; "Nvidia halts AI chip shipments to China" plus one paragraph 0.166; a market wrap mentioning Apple once 0.115-0.127.
   - Local database (74 items, 7-symbol sample Watchlist): all 17 items that passed were symbol-tagged; the best untagged score was 0.06.
   - In practice the section is driven by source tags (mostly EODHD News). Options for a follow-up requirement: lower the threshold (for example 0.12), score against the title plus the first sentence only, or replace cosine with profile-term coverage. Each needs a new or superseding requirement.
2. **Search ties.** Ties inside a rank tier are broken by code (as specified), so "micro" lists ALGM, AMD and HOLO before MSFT. A popularity or market-cap tie-breaker would need a new requirement and a data source.
3. **Watchlist scope.** Only active catalog instruments can be added, so HK and CN A-share symbols (for example `0700.HK`) cannot be on the server Watchlist until their exchanges are in the catalog. They can still be opened from the search box by typing the full code and pressing Enter, and `WORKER_WATCHLIST` still refreshes them.
4. **Secret in logs (fixed).** httpx logs full request URLs at INFO, including `api_token`. Both worker entry points now set the `httpx` and `httpcore` loggers to WARNING (regression test in `tests/offline/unit/test_instrument_catalog.py`).
