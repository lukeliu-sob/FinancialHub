"""Static checks of the Vue frontend for REQ-FH-028..030 and REQ-FH-033 (copy clean-up, news
pagination, Watchlist layout, price chart with duration selector; REQ-FH-033 supersedes REQ-FH-031). Behaviour of the pure helpers is covered by Vitest in
frontend/tests/; these tests keep the wiring and removed copy under the offline gate."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import httpx

from backend.ai.gateway import LLMGateway
from backend.api.app import create_app
from backend.api.view_models import build_market_view
from backend.core.config import Settings
from backend.core.models import OHLCVBar
from backend.providers.base import BaseMarketProvider
from backend.storage.database import DatabaseManager
from backend.storage.market_store import ReadThroughStore

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "frontend" / "src"
COMPONENTS = SRC / "components"


def _read(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def _all_frontend_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in SRC.rglob("*") if p.suffix in {".vue", ".ts", ".css"})


REMOVED_COPY = [
    "Aggregates T1 official sources",
    "Intelligence Hub</span>",
    "Track the latest prices, health status and related news",
    '<span class="mode-pill">Watchlist</span>',
    "for a guarded narrative based on real market data",
    "relevance ≥",
    "no AI used",
    "(relevance {{",
    "watchlist-summary",
    "plain-language health card(s)",
]


@pytest.mark.parametrize("snippet", REMOVED_COPY)
def test_removed_copy_is_gone(snippet: str) -> None:
    """REQ-FH-028: listed explanatory copy no longer appears in the frontend or view models."""
    haystack = _all_frontend_text() + (ROOT / "backend" / "api" / "view_models.py").read_text(encoding="utf-8")
    assert snippet not in haystack


def test_plain_summary_drops_card_count_sentence() -> None:
    base = datetime(2026, 11, 1, tzinfo=timezone.utc)
    bars = [
        OHLCVBar(symbol="AAPL.US", bar_timestamp=base + timedelta(days=i), open=1 + i, high=2 + i, low=0.5 + i,
                 close=1.5 + i, adjusted_close=1.5 + i, volume=10)
        for i in range(25)
    ]
    view = build_market_view("AAPL.US", bars, [])
    assert view.plain_summary == "AAPL.US last closed at 25.50 (+4.08% vs prior close)."
    assert "Showing" not in view.plain_summary


def test_safety_and_traceability_text_is_kept() -> None:
    """REQ-FH-028 keeps the disclaimer (REQ-FH-004), badges (REQ-FH-010) and matched terms (REQ-FH-024)."""
    app = _read("App.vue")
    assert 'class="disclaimer-footer"' in app and "not investment advice" in app
    assert "<CredibilityBadge" in _read("components/NewsFeedList.vue")
    watchlist = _read("components/WatchlistView.vue")
    assert "<CredibilityBadge" in watchlist
    assert "entry.matched_terms" in watchlist and "entry.symbol" in watchlist


def _empty_state_texts() -> list[str]:
    texts: list[str] = []
    for path in COMPONENTS.glob("*.vue"):
        text = path.read_text(encoding="utf-8")
        texts += re.findall(r'\bempty-text="([^"]+)"', text)
        texts += re.findall(r':empty-text="`([^`]+)`"', text)
        texts += [m.strip() for m in re.findall(r'class="[^"]*empty-state[^"]*">([^<]+)<', text)]
    return texts


def test_empty_states_are_one_sentence() -> None:
    texts = _empty_state_texts()
    assert len(texts) >= 7  # News Hub, Beginner, Pro, Watchlist, Focus, Search (no query, no match)
    for text in texts:
        assert len(re.findall(r"[.!?](\s|$)", text.strip())) <= 1, text


@pytest.mark.parametrize("view", ["NewsHubView.vue", "BeginnerDashboard.vue", "ProDashboard.vue"])
def test_news_lists_use_shared_paginated_component(view: str) -> None:
    """REQ-FH-029: every news list goes through NewsFeedList; no view renders its own item loop."""
    text = _read(f"components/{view}")
    assert "<NewsFeedList" in text
    assert 'v-for="(item, idx) in' not in text
    assert 'class="intel-item"' not in text


def test_news_feed_list_pages_locally_with_5_to_10_items() -> None:
    feed = _read("components/NewsFeedList.vue")
    pagination = _read("utils/pagination.ts")
    assert "pageSlice(" in feed and "Page {{ currentPage }} of {{ totalPages }}" in feed
    assert "PAGE_SIZE_MIN = 5" in pagination and "PAGE_SIZE_MAX = 10" in pagination
    assert "PAGE_SIZE_DEFAULT = 5" in pagination
    assert "localStorage" in feed
    # 0 extra API requests: the component imports nothing from the API client except safeHref.
    assert re.findall(r"import \{([^}]*)\} from \"../services/apiClient\"", feed) == [" safeHref "]


def test_watchlist_cards_come_before_focus_section() -> None:
    """REQ-FH-030: search, then cards, then focus; 5 at a time with a rotating Refresh button."""
    text = _read("components/WatchlistView.vue")
    template = text[text.index("<template>"):]
    search = template.index("<InstrumentSearch")
    grid = template.index('class="watchlist-grid"')
    focus = template.index('class="panel focus-panel"')
    assert search < grid < focus
    assert "rotateWindow(focusCandidates.value, focusStart.value, FOCUS_WINDOW_SIZE)" in text
    assert ':disabled="!focusCanRotate"' in template and "Refresh" in template
    assert 'v-for="entry in visibleFocus"' in template
    assert "FOCUS_WINDOW_SIZE = 5" in _read("utils/pagination.ts")


def test_price_chart_has_axes_latest_marker_and_tooltip() -> None:
    """REQ-FH-033: axis labels, latest marker, hover/keyboard tooltip, text alternative, no chart library."""
    pro = _read("components/ProDashboard.vue")
    for marker in ("chart-axis-price", "chart-axis-time", "chart-latest", "chart-tooltip"):
        assert marker in pro
    assert 'tabindex="0"' in pro and '@keydown="handleKey"' in pro and '@mousemove="handlePointer"' in pro
    assert '"ArrowLeft"' in pro and '"ArrowRight"' in pro
    assert ':aria-label="chart.summary"' in pro and "adjusted close from" in pro
    assert "niceTicks(" in pro and "dateTickIndices(" in pro and "nearestIndex(" in pro
    assert "fetch" not in pro.split("</script>")[0]  # draws from the bars already in the response
    package = (ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
    assert '"vue"' in package
    for lib in ("chart.js", "echarts", "d3", "apexcharts", "highcharts"):
        assert f'"{lib}"' not in package


def test_duration_selector_is_wired_with_one_request_per_change() -> None:
    """REQ-FH-033: five duration buttons; a change reloads the Pro View once with start_date."""
    pro = _read("components/ProDashboard.vue")
    scale = _read("utils/chartScale.ts")
    app = _read("App.vue")
    client = _read("services/apiClient.ts")
    assert 'v-for="key in DURATION_KEYS"' in pro and "emit('select-duration', key)" in pro
    assert "No price data for this period." in pro
    assert '"1M": 30' in scale and '"3Y": 1095' in scale
    assert 'params.set("start_date", options.startDate)' in client
    body = app[app.index("function selectDuration"):app.index("function toggleMode")]
    assert body.count("loadMarket()") == 1
    assert "if (proDuration.value === key) return;" in body
    assert "durationStartDate(proDuration.value)" in app
    # Opening another symbol or switching mode returns to the instrument's default window.
    assert app.count("proDuration.value = null;") == 2


class _HistoryProvider(BaseMarketProvider):
    provider_id = "fixture"

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def fetch_ohlcv(self, symbol, start_date, end_date):
        self.calls.append((start_date, end_date))
        day = start_date
        bars = []
        while day <= end_date:
            ts = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
            bars.append(OHLCVBar(symbol=symbol, bar_timestamp=ts, open=10, high=11, low=9, close=10, adjusted_close=10, volume=1))
            day += timedelta(days=1)
        return bars


@pytest.mark.asyncio
async def test_market_route_start_date_returns_only_bars_in_period(tmp_path) -> None:
    """REQ-FH-033: the Pro View for a duration covers exactly start_date..today and reports asset_class."""
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'dur.db'}")
    await db.init_db()
    try:
        provider = _HistoryProvider()
        app = create_app(
            Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'dur.db'}", auth_enabled=False, llm_enabled=False),
            db=db,
            market_store=ReadThroughStore(db, provider),
            llm_gateway=LLMGateway(enabled=False),
        )
        today = datetime.now(timezone.utc).date()
        start = today - timedelta(days=30)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/api/v1/market/AAPL.US", params={"mode": "pro", "start_date": start.isoformat()})
        assert resp.status_code == 200
        body = resp.json()
        dates = [b["bar_timestamp"][:10] for b in body["bars"]]
        assert dates[0] == start.isoformat() and dates[-1] == today.isoformat()
        assert len(dates) == 31
        assert provider.calls == [(start, today)]
        assert "asset_class" in body and body["asset_class"] is None
    finally:
        await db.close()


def test_search_page_and_search_button_are_wired() -> None:
    """REQ-FH-035: Search button and Enter route to the Search page; the page pages and filters via the API."""
    box = _read("components/InstrumentSearch.vue")
    page = _read("components/SearchView.vue")
    app = _read("App.vue")
    nav = _read("components/SidebarNav.vue")
    assert "searchBoxAction(" in box and 'emit("search", action.query)' in box
    assert "@click=\"submitSearch('button')\"" in box and 'v-if="showSearchButton"' in box
    assert ':show-search-button="true"' in app and '@search="openSearchPage"' in app
    assert "<SearchView" in app and "search: \"Search\"" in app
    assert "selectNav('search')" in nav
    # Result fields and actions.
    for field in ("item.symbol", "item.name_en", "item.asset_class", "item.listing_exchange", "item.currency"):
        assert field in page
    assert "emit('open-symbol', item.symbol)" in page and "emit('add-symbol', item.symbol)" in page
    assert "★ Watching" in page
    assert "Page {{ page }} of {{ totalPages }}" in page and "{{ total }} matches" in page
    assert 'v-for="f in ASSET_CLASS_FILTERS"' in page and 'v-for="ex in EXCHANGE_FILTERS"' in page
    # Requests only on submit, filter or page change: load() is called from exactly those handlers.
    script = page.split("</script>")[0]
    assert script.count("searchInstruments(") == 1
    assert script.count("void load()") == 4  # submit, setAssetClass, setExchange, goPage
    assert "watch(draft" not in script and 'v-model="draft"' in page
    for handler in ("function setAssetClass", "function setExchange"):
        body = script[script.index(handler):].split("\n}\n", 1)[0]
        assert "page.value = 1;" in body



def test_quick_picks_come_only_from_the_watchlist() -> None:
    """REQ-FH-036: no hard-coded quick-pick symbols; the bar is driven by quickPicksView."""
    app = _read("App.vue")
    assert "QUICK_PICKS =" not in app
    assert '"AAPL.US", "0700.HK", "600519.SHG"' not in app
    assert "quickPicksView(watchlistState.value, watchlist.value)" in app
    assert 'v-for="preset in quickPicks.symbols"' in app
    assert "QUICK_PICKS_EMPTY_HINT" in app
    assert 'watchlistState.value = "loaded"' in app


def test_news_hub_source_control_replaces_single_source_dropdown() -> None:
    """REQ-FH-038: three-mode Sources control wired to source_id / exclude_source_id."""
    hub = _read("components/NewsHubView.vue")
    helpers = _read("utils/newsSources.ts")
    client = _read("services/apiClient.ts")
    assert 'v-model="selectedSource"' not in hub
    assert "All sources" in helpers and "Only selected" in helpers and "All except selected" in helpers
    assert "SOURCE_MODE_OPTIONS" in hub and 'type="checkbox"' in hub
    assert "sourceQuery(sourceFilter.value)" in hub
    assert "saveSourceFilter(browserStorage()" in hub and "loadSourceFilter(browserStorage())" in hub
    assert "NO_SOURCE_SELECTED_TEXT" in hub
    assert 'params.append("exclude_source_id", id)' in client
    assert 'params.append("source_id", id)' in client


def test_req_fh_041_source_display_names_cover_backend_sources() -> None:
    """REQ-FH-041: every backend source_id has a display name in the frontend mapping."""
    from backend.providers.news.pipeline import WAVE2_RSS_FEEDS

    news_dir = ROOT / "backend" / "providers" / "news"
    backend_ids = {feed[0] for feed in WAVE2_RSS_FEEDS}
    for path in news_dir.glob("*.py"):
        backend_ids.update(re.findall(r'source_id\s*=\s*"([a-z0-9_]+)"', path.read_text(encoding="utf-8")))
    assert {"fed_press_rss", "cnbc_markets_rss", "sina_7x24", "hacker_news", "eodhd_news", "zhihu_open"} <= backend_ids
    assert len(backend_ids) >= 13

    helpers = _read("utils/newsSources.ts")
    block = helpers.split("SOURCE_DISPLAY_NAMES", 1)[1].split("};", 1)[0]
    mapped = dict(re.findall(r'^\s*([a-z0-9_]+):\s*"([^"]+)"', block, flags=re.MULTILINE))
    missing = sorted(backend_ids - set(mapped))
    assert missing == [], f"source IDs without a display name: {missing}"
    assert mapped["cnbc_markets_rss"] == "CNBC"


def test_req_fh_041_sources_dropdown_and_display_name_labels() -> None:
    """REQ-FH-041: one Sources dropdown; source pills show display names, not raw IDs."""
    hub = _read("components/NewsHubView.vue")
    feed = _read("components/NewsFeedList.vue")
    watchlist = _read("components/WatchlistView.vue")

    assert 'class="panel source-filter"' not in hub and "<fieldset" not in hub
    assert hub.count('class="source-dropdown"') == 1
    assert ':aria-expanded="sourceMenuOpen"' in hub and "sourceFilterSummary(" in hub
    assert '"Escape"' in hub and '"pointerdown"' in hub
    assert "{{ src.name }}" in hub and "{{ src.id }}" not in hub
    assert "sourceMatchesKeyword(item.source_id, q)" in hub

    assert "{{ item.source_id }}" not in feed
    assert "sourceDisplayName(item.source_id)" in feed
    assert "{{ entry.card.source_id }}" not in watchlist
    assert "sourceDisplayName(entry.card.source_id)" in watchlist
