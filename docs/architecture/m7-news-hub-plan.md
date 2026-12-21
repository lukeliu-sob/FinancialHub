# M7 News Hub Sources, Article Text and Quick Picks (Draft Plan)

> Requirements REQ-FH-036..040, approved by the owner on 2026-12-18 and implemented. Owner decisions in section 6, implementation notes in section 7.

## 1. Owner request (2026-12-18)

1. Quick picks show products that were never added while the page renders.
2. News Hub source selection should allow include and exclude, not one source only.
3. Add more news sources.
4. Does the News Hub store raw text? If not, is it feasible?

## 2. Quick picks

Cause: `frontend/src/App.vue` renders `watchlist.length ? watchlist : QUICK_PICKS` with `QUICK_PICKS = ["AAPL.US", "0700.HK", "600519.SHG"]`. The Watchlist arrives from `GET /api/v1/watchlist` after mount, so the three defaults flash on every load, and stay for an empty Watchlist.

REQ-FH-036: show only Watchlist symbols; nothing while loading; a one-line hint pointing to search when empty or failed. Pure helper in `frontend/src/utils/` tested by `frontend/tests/quickPicks.test.ts`.

## 3. Source include and exclude

Today: one `<select>` (All sources or one `source_id`), and `GET /api/v1/intelligence` takes a single `source_id`.

- REQ-FH-037 (API): `source_id` repeatable (include), new `exclude_source_id` repeatable (exclude), max 20 each, unknown IDs match nothing, facets unaffected. One `source_id` keeps the REQ-FH-016 meaning, so REQ-FH-016 is extended, not superseded.
- REQ-FH-038 (UI): Sources control with modes All sources / Only selected / All except selected, one checkbox per available source with its tier badge, choice saved in localStorage, page reset on change.

## 4. More sources

Live probe on 2026-12-18 with `FinancialHub/0.1 (RSS reader)`:

| Candidate | Result | Draft tier | In REQ-FH-039 |
|---|---|---|---|
| ECB press (`ecb.europa.eu/rss/press.xml`) | 200 | T1_OFFICIAL | yes (also closes the REQ-FH-009 gap: ECB was named but never wired) |
| BIS press releases (`bis.org/doclist/all_pressrels.rss`) | 200 | T1_OFFICIAL | yes |
| MarketWatch top stories (`feeds.content.dowjones.io/public/rss/mw_topstories`) | 200 | T2_MEDIA | yes |
| WSJ Markets (`feeds.a.dj.com/rss/RSSMarketsMain.xml`) | 200 | T2_MEDIA | yes (teaser summaries only) |
| FT Markets (`ft.com/markets?format=rss`) | 200 | T2_MEDIA | yes (teaser summaries only) |
| InvestingLive (`investinglive.com/feed/`) | 200 | T2_MEDIA | yes |
| SCMP Business (`scmp.com/rss/92/feed`) | 200 | T2_MEDIA | yes |
| IMF news RSS | 403 | - | no |
| SEC EDGAR current 8-K Atom | 403 (needs a contact User-Agent) | - | no |
| Yahoo Finance RSS | 404 | - | no |

Not probed yet, possible later: GDELT (async worker only, ADR-004), CNINFO announcements through AKShare, a self-hosted RSSHub.

## 5. Full article text

Answer to question 4: partly. `IntelligenceItem.raw_text` (a `Text` column, no length limit) holds whatever the source payload carries. Local database on 2026-12-18:

| source_id | items | mean raw_text chars | max | items no longer than the title |
|---|---|---|---|---|
| eodhd_news | 125 | 3,573 | 15,439 | 1 |
| hacker_news | 3 | 1,581 | 4,218 | 1 |
| zhihu_open | 42 | 168 | 366 | 4 |
| cnbc_markets_rss | 23 | 131 | 163 | 3 |
| sina_7x24 | 143 | 127 | 448 | 81 |
| fed_press_rss | 23 | 114 | 208 | 23 |

So EODHD stores full bodies; RSS sources store one or two sentence summaries; Sina flashes are short by design; Zhihu gives excerpts. The UI shows a 220-character snippet, Focus scoring reads the first 1,000 characters, and LLM prompts the first 2,000.

Feasibility: yes. REQ-FH-040 drafts a worker-only fetch step that downloads the article page for opted-in sources, extracts the main text deterministically and stores it in a separate `full_text` field with a status. Design points:

- Separate field, so `raw_text` and `content_hash` (which hashes the first 512 characters of `raw_text`) never change and deduplication stays stable.
- Polite: robots.txt, 1 request per domain per 5 s, 15 s timeout, 2 MB cap; never from a GET route (REQ-FH-018).
- Safe: same `UntrustedTextEnvelope` path as `raw_text` (REQ-FH-003).
- Storage: about 5-10 KB per article; at a few hundred items per day this is a few MB per day in SQLite.
- Limits: WSJ and FT are paywalled (status `empty_or_paywalled`); CNBC and MarketWatch pages are mostly readable; Fed, ECB and BIS pages are public.
- Copyright: stored for personal reading and analysis only; excluded from quant exports.
- Needs a new dependency for HTML main-text extraction (draft: `trafilatura`), and a database migration for three new columns.

## 6. Owner decisions (2026-12-18)

Original open questions and answers:


1. Quick picks with an empty Watchlist: hint sentence only (draft), or keep a few defaults clearly labelled "Suggestions"? **Answer: the hint sentence, as approved.**
2. Source filter choice: browser localStorage (draft) or server-side like the Watchlist? **Answer: browser localStorage.**
3. Which of the seven new sources to keep; any Chinese-language sources wanted besides Sina and Zhihu? **Answer: keep all seven as approved; a request for still more English and official sources was withdrawn for now.**
4. Full text: which sources go in `ARTICLE_TEXT_SOURCES` by default (draft: fed_press_rss, ecb_press_rss, bis_press_rss, cnbc_markets_rss, marketwatch_top_rss)? Should the News Hub get a reader view for `full_text`? Should quant exports ever include it? **Answer: every source except T3_SOCIAL gets full text; no reader view for now; exports exclude it as approved.**
5. Is `trafilatura` acceptable as a new dependency, or should this get an ADR first? **Answer: accepted.**

## 7. Implementation notes

- Quick picks: `frontend/src/utils/quickPicks.ts` (`quickPicksView`); the bar is hidden while the Watchlist loads and shows the hint sentence when it is empty or failed to load.
- API: `GET /api/v1/intelligence` takes repeated `source_id` and `exclude_source_id` (max 20 each, HTTP 422 above that) and now also returns `source_tiers` (source ID to Credibility Tier) so the UI can label each checkbox.
- News Hub: `frontend/src/utils/newsSources.ts`; checkboxes appear in the Only selected and All except selected modes; the last seen source list is stored with the choice so checkboxes render before the first response.
- Sources: `WAVE2_RSS_FEEDS` in `backend/providers/news/pipeline.py`.
- Full text: `backend/providers/news/article_text.py` (`ArticleTextFetcher`), called by the worker at the end of each cycle (at most 40 pages per cycle). Results go to the new table `intelligence_article_texts` (content_hash, full_text, full_text_status, full_text_fetched_at), which `init_db` creates on existing databases without a migration; the ingested row is never updated. Extracted text under 200 characters counts as `empty_or_paywalled` (teasers and subscribe stubs). An unreachable robots.txt (5xx or network error) blocks the domain for the cycle; a missing one (4xx) allows all. Default `ARTICLE_TEXT_SOURCES` is every T1_OFFICIAL and T2_MEDIA source (`backend/core/config.py`). `POST /api/v1/analysis` attaches `full_text` (status ok only) to items before wrapping them in `UntrustedTextEnvelope`.
