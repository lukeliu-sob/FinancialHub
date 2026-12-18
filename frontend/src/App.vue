<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import BeginnerDashboard from "./components/BeginnerDashboard.vue";
import InstrumentSearch from "./components/InstrumentSearch.vue";
import NewsHubView from "./components/NewsHubView.vue";
import ProDashboard from "./components/ProDashboard.vue";
import SearchView from "./components/SearchView.vue";
import SidebarNav from "./components/SidebarNav.vue";
import WatchlistView from "./components/WatchlistView.vue";
import {
  ApiError,
  addWatchlistSymbol,
  fetchAnalysis,
  fetchHealth,
  fetchIntelligence,
  fetchMarketView,
  fetchWatchlist,
  refreshIntelligence,
  removeWatchlistSymbol,
} from "./services/apiClient";
import { durationStartDate, type DurationKey } from "./utils/chartScale";
import { QUICK_PICKS_EMPTY_HINT, quickPicksView, type WatchlistLoadState } from "./utils/quickPicks";
import type {
  AnalysisResponse,
  HealthResponse,
  MarketViewResponse,
  NavSection,
  UIMode,
  WatchlistItemDTO,
} from "./types/api";

const TOKEN_STORAGE_KEY = "fh_session_api_token";
// REQ-FH-022: the server Watchlist is the source of truth; this legacy key is uploaded once.
const LEGACY_WATCHLIST_STORAGE_KEY = "fh_watchlist_v1";

function readLegacyWatchlist(): string[] {
  try {
    const raw = localStorage.getItem(LEGACY_WATCHLIST_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      const cleaned = parsed
        .map((s) => (typeof s === "string" ? s.trim().toUpperCase() : ""))
        .filter(Boolean);
      return Array.from(new Set(cleaned));
    }
  } catch {
    // ignore storage errors
  }
  return [];
}

function clearLegacyWatchlist() {
  try {
    localStorage.removeItem(LEGACY_WATCHLIST_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
}

const activeSection = ref<NavSection>("market");
const mobileNavOpen = ref(false);

// REQ-FH-010: Default to UIMode.BEGINNER with one-click toggle to UIMode.PRO
const mode = ref<UIMode>("beginner");
const symbol = ref<string>("AAPL.US");
const watchlistItems = ref<WatchlistItemDTO[]>([]);
const watchlist = computed(() => watchlistItems.value.map((i) => i.symbol));
const watchlistNames = computed<Record<string, string>>(() =>
  Object.fromEntries(watchlistItems.value.filter((i) => i.name_en).map((i) => [i.symbol, i.name_en as string]))
);
const watchlistNotice = ref<string | null>(null);
// REQ-FH-036: quick picks come only from the loaded Watchlist.
const watchlistState = ref<WatchlistLoadState>("loading");
const quickPicks = computed(() => quickPicksView(watchlistState.value, watchlist.value));
const apiToken = ref<string>(sessionStorage.getItem(TOKEN_STORAGE_KEY) ?? "");
const authRequired = ref<boolean>(false);

const health = ref<HealthResponse | null>(null);
const healthOnline = ref<boolean>(false);
const newsCount = ref<number | null>(null);

const viewData = ref<MarketViewResponse | null>(null);
// REQ-FH-033: Pro View chart duration; null = the server's default window for the instrument.
const proDuration = ref<DurationKey | null>(null);
const analysisData = ref<AnalysisResponse | null>(null);
const analysisSymbol = ref<string | null>(null);
const analysisError = ref<string | null>(null);
const loading = ref<boolean>(false);
const analyzing = ref<boolean>(false);
const refreshingSymbolNews = ref<boolean>(false);
const errorMsg = ref<string | null>(null);

let marketSeq = 0;
let analysisSeq = 0;
let marketController: AbortController | null = null;
let analysisController: AbortController | null = null;

const SECTION_TITLES: Record<NavSection, string> = {
  market: "Markets",
  news: "News Hub",
  watchlist: "Watchlist",
  search: "Search",
};

// REQ-FH-035: each topbar search bumps the nonce so the Search page reruns even for the same text.
const searchRequest = ref<{ query: string; nonce: number }>({ query: "", nonce: 0 });

function openSearchPage(query: string) {
  searchRequest.value = { query, nonce: searchRequest.value.nonce + 1 };
  activeSection.value = "search";
}

const visibleAnalysis = computed(() => {
  if (!viewData.value || !analysisData.value) return null;
  return analysisSymbol.value === viewData.value.symbol ? analysisData.value : null;
});

const isCurrentSymbolWatched = computed(() => watchlist.value.includes(symbol.value));

async function loadHealthAndNewsCount() {
  try {
    health.value = await fetchHealth();
    healthOnline.value = true;
  } catch {
    healthOnline.value = false;
  }
  try {
    const intel = await fetchIntelligence({ limit: 1 }, apiToken.value);
    newsCount.value = intel.total_cached;
  } catch {
    // ignore badge count failure
  }
}

function describeWatchlistError(err: unknown): string {
  if (err instanceof ApiError && err.status === 401) {
    authRequired.value = true;
  }
  if (err instanceof ApiError && err.status === 404) {
    return "Only active catalog instruments (NASDAQ, HKEX, SSE, SZSE) can be added to the Watchlist.";
  }
  return err instanceof Error ? err.message : String(err);
}

async function loadServerWatchlist() {
  try {
    let resp = await fetchWatchlist(apiToken.value);
    const legacy = readLegacyWatchlist();
    if (resp.count === 0 && legacy.length) {
      const skipped: string[] = [];
      for (const sym of legacy) {
        try {
          resp = await addWatchlistSymbol(sym, apiToken.value);
        } catch (err) {
          if (err instanceof ApiError && err.status === 401) throw err;
          skipped.push(sym);
        }
      }
      clearLegacyWatchlist();
      if (skipped.length) {
        watchlistNotice.value = `Moved your saved Watchlist to the server. Not in the Instrument Catalog, so not added: ${skipped.join(", ")}.`;
      }
    }
    watchlistItems.value = resp.items;
    watchlistState.value = "loaded";
  } catch (err) {
    if (watchlistState.value === "loading") watchlistState.value = "failed";
    watchlistNotice.value = describeWatchlistError(err);
  }
}

function saveTokenAndReload(token: string) {
  const trimmed = token.trim();
  apiToken.value = trimmed;
  if (trimmed) {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, trimmed);
  } else {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  }
  authRequired.value = false;
  void loadHealthAndNewsCount();
  void loadServerWatchlist();
  if (activeSection.value === "market") {
    void loadMarket();
  }
}

async function loadMarket() {
  marketController?.abort();
  analysisController?.abort();
  marketController = new AbortController();
  const reqId = ++marketSeq;
  analysisSeq++;

  loading.value = true;
  errorMsg.value = null;
  authRequired.value = false;
  analysisData.value = null;
  analysisSymbol.value = null;
  analysisError.value = null;

  try {
    const startDate = mode.value === "pro" && proDuration.value ? durationStartDate(proDuration.value) : null;
    const resp = await fetchMarketView(symbol.value, mode.value, apiToken.value, marketController.signal, {
      startDate,
    });
    if (reqId !== marketSeq) return;
    viewData.value = resp;
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    if (reqId !== marketSeq) return;
    if (err instanceof ApiError && err.status === 401) {
      authRequired.value = true;
    }
    errorMsg.value = err instanceof Error ? err.message : String(err);
    viewData.value = null;
  } finally {
    if (reqId === marketSeq) {
      loading.value = false;
    }
  }
}

async function handleRefreshSymbolNews(sym: string) {
  refreshingSymbolNews.value = true;
  errorMsg.value = null;
  try {
    await refreshIntelligence({ symbol: sym, limitPerSource: 10 }, apiToken.value);
    await loadMarket();
    void loadHealthAndNewsCount();
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      authRequired.value = true;
    }
    errorMsg.value = err instanceof Error ? err.message : String(err);
  } finally {
    refreshingSymbolNews.value = false;
  }
}

async function runAnalysis() {
  analysisController?.abort();
  analysisController = new AbortController();
  const reqId = ++analysisSeq;
  const targetSymbol = symbol.value;

  analyzing.value = true;
  analysisError.value = null;

  try {
    const resp = await fetchAnalysis(
      targetSymbol,
      "Summarize recent price action, risk indicators, and news credibility.",
      apiToken.value,
      analysisController.signal
    );
    if (reqId !== analysisSeq || targetSymbol !== symbol.value) return;
    analysisData.value = resp;
    analysisSymbol.value = targetSymbol;
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    if (reqId !== analysisSeq) return;
    if (err instanceof ApiError && err.status === 401) {
      authRequired.value = true;
    }
    analysisError.value = err instanceof Error ? err.message : String(err);
  } finally {
    if (reqId === analysisSeq) {
      analyzing.value = false;
    }
  }
}

function selectDuration(key: DurationKey) {
  if (proDuration.value === key) return;
  proDuration.value = key;
  void loadMarket(); // exactly one market-view request per duration change
}

function toggleMode() {
  mode.value = mode.value === "beginner" ? "pro" : "beginner";
  proDuration.value = null;
  if (activeSection.value === "market") {
    void loadMarket();
  }
}

function openSymbol(sym: string) {
  const cleaned = sym.trim().toUpperCase();
  if (!cleaned) return;
  symbol.value = cleaned;
  proDuration.value = null;
  activeSection.value = "market";
  void loadMarket();
}

async function addWatchSymbol(sym: string) {
  const cleaned = sym.trim().toUpperCase();
  if (!cleaned || watchlist.value.includes(cleaned)) return;
  watchlistNotice.value = null;
  try {
    watchlistItems.value = (await addWatchlistSymbol(cleaned, apiToken.value)).items;
  } catch (err) {
    watchlistNotice.value = describeWatchlistError(err);
  }
}

async function removeWatchSymbol(sym: string) {
  watchlistNotice.value = null;
  try {
    watchlistItems.value = (await removeWatchlistSymbol(sym, apiToken.value)).items;
  } catch (err) {
    watchlistNotice.value = describeWatchlistError(err);
  }
}

function toggleWatchSymbol(sym: string) {
  if (watchlist.value.includes(sym)) {
    void removeWatchSymbol(sym);
  } else {
    void addWatchSymbol(sym);
  }
}

function selectSection(section: NavSection) {
  activeSection.value = section;
  if (section === "market" && !viewData.value) {
    void loadMarket();
  }
}

onMounted(() => {
  void loadHealthAndNewsCount();
  void loadServerWatchlist();
  void loadMarket();
});
</script>

<template>
  <div class="dashboard-layout">
    <SidebarNav
      :active-section="activeSection"
      :news-count="newsCount"
      :watchlist-count="watchlist.length"
      :health="health"
      :health-online="healthOnline"
      :api-token="apiToken"
      :auth-required="authRequired"
      :mobile-open="mobileNavOpen"
      @select="selectSection"
      @save-token="saveTokenAndReload"
      @close-mobile="mobileNavOpen = false"
    />

    <div class="workspace-shell">
      <header class="topbar">
        <div class="topbar-left">
          <button
            type="button"
            class="mobile-menu-btn"
            aria-label="Open navigation menu"
            @click="mobileNavOpen = !mobileNavOpen"
          >
            ☰
          </button>
          <h1 class="page-title">{{ SECTION_TITLES[activeSection] }}</h1>
        </div>

        <div class="controls">
          <InstrumentSearch
            :api-token="apiToken"
            :watchlist="watchlist"
            id-prefix="topbar-search"
            :show-search-button="true"
            @search="openSearchPage"
            @open-symbol="openSymbol"
            @add-symbol="addWatchSymbol"
            @auth-required="authRequired = true"
          />

          <button
            v-if="activeSection === 'market'"
            type="button"
            class="btn-toggle"
            :aria-pressed="mode === 'pro'"
            @click="toggleMode"
          >
            Switch to {{ mode === "beginner" ? "Pro View" : "Beginner View" }}
          </button>
        </div>
      </header>

      <main class="main-content">
        <div v-if="authRequired" class="error-banner" role="alert">
          <strong>Authentication required (401):</strong> enter an API token under "Connection &amp; Token Settings" at the bottom left and click Save.
        </div>

        <div v-if="watchlistNotice" class="watchlist-notice" role="status">
          {{ watchlistNotice }}
          <button type="button" class="link-btn" @click="watchlistNotice = null">Dismiss</button>
        </div>

        <template v-if="activeSection === 'market'">
          <div v-if="quickPicks.symbols.length || quickPicks.showHint" class="quick-bar">
            <span class="muted">Quick picks:</span>
            <span v-if="quickPicks.showHint" class="muted">{{ QUICK_PICKS_EMPTY_HINT }}</span>
            <button
              v-for="preset in quickPicks.symbols"
              :key="preset"
              type="button"
              class="chip"
              :class="{ active: symbol === preset }"
              :aria-pressed="symbol === preset"
              @click="openSymbol(preset)"
            >
              {{ preset }}
            </button>
          </div>

          <div v-if="errorMsg && !authRequired" class="error-banner" role="alert">
            <strong>Could not load market data:</strong> {{ errorMsg }}
          </div>
          <div v-else-if="loading" class="loading-box" aria-live="polite" aria-busy="true">
            Loading {{ symbol }} ({{ mode }} mode)...
          </div>

          <template v-else-if="viewData">
            <BeginnerDashboard
              v-if="viewData.mode === 'beginner'"
              :view="viewData"
              :analysis="visibleAnalysis"
              :analysis-error="analysisError"
              :analyzing="analyzing"
              :is-watched="isCurrentSymbolWatched"
              :refreshing-news="refreshingSymbolNews"
              @run-analysis="runAnalysis"
              @toggle-watch="toggleWatchSymbol"
              @refresh-symbol-news="handleRefreshSymbolNews"
              @open-news-hub="selectSection('news')"
            />
            <ProDashboard
              v-else
              :view="viewData"
              :duration="proDuration"
              @select-duration="selectDuration"
              :is-watched="isCurrentSymbolWatched"
              :refreshing-news="refreshingSymbolNews"
              @toggle-watch="toggleWatchSymbol"
              @refresh-symbol-news="handleRefreshSymbolNews"
              @open-news-hub="selectSection('news')"
            />
          </template>
        </template>

        <NewsHubView
          v-else-if="activeSection === 'news'"
          :api-token="apiToken"
          @open-symbol="openSymbol"
          @update-count="(total) => (newsCount = total)"
          @auth-required="authRequired = true"
        />

        <SearchView
          v-else-if="activeSection === 'search'"
          :request="searchRequest"
          :watchlist="watchlist"
          :api-token="apiToken"
          @open-symbol="openSymbol"
          @add-symbol="addWatchSymbol"
          @auth-required="authRequired = true"
        />

        <WatchlistView
          v-else
          :watchlist="watchlist"
          :names="watchlistNames"
          :api-token="apiToken"
          @open-symbol="openSymbol"
          @add-symbol="addWatchSymbol"
          @remove-symbol="removeWatchSymbol"
          @auth-required="authRequired = true"
        />
      </main>

      <footer class="disclaimer-footer">
        <p>
          {{
            viewData?.disclaimer ??
            "Informational purposes only — not investment advice. Automated summaries, indicators, and experimental forecasts do not guarantee future results."
          }}
        </p>
        <span v-if="viewData?.data_timestamp_utc && viewData.latest_price !== null" class="muted">
          Data UTC: {{ viewData.data_timestamp_utc }}
        </span>
      </footer>
    </div>
  </div>
</template>
