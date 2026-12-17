<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import BeginnerDashboard from "./components/BeginnerDashboard.vue";
import NewsHubView from "./components/NewsHubView.vue";
import ProDashboard from "./components/ProDashboard.vue";
import SidebarNav from "./components/SidebarNav.vue";
import WatchlistView from "./components/WatchlistView.vue";
import {
  ApiError,
  fetchAnalysis,
  fetchHealth,
  fetchIntelligence,
  fetchMarketView,
  refreshIntelligence,
} from "./services/apiClient";
import type {
  AnalysisResponse,
  HealthResponse,
  MarketViewResponse,
  NavSection,
  UIMode,
} from "./types/api";

const DEFAULT_WATCHLIST = ["AAPL.US", "0700.HK", "600519.SHG"];
const TOKEN_STORAGE_KEY = "fh_session_api_token";
const WATCHLIST_STORAGE_KEY = "fh_watchlist_v1";

function loadSavedWatchlist(): string[] {
  try {
    const raw = localStorage.getItem(WATCHLIST_STORAGE_KEY);
    if (!raw) return [...DEFAULT_WATCHLIST];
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
  return [...DEFAULT_WATCHLIST];
}

function persistWatchlist(list: string[]) {
  try {
    localStorage.setItem(WATCHLIST_STORAGE_KEY, JSON.stringify(list));
  } catch {
    // ignore storage errors
  }
}

const activeSection = ref<NavSection>("market");
const mobileNavOpen = ref(false);

// REQ-FH-010: Default to UIMode.BEGINNER with one-click toggle to UIMode.PRO
const mode = ref<UIMode>("beginner");
const symbol = ref<string>("AAPL.US");
const customSymbol = ref<string>("AAPL.US");
const watchlist = ref<string[]>(loadSavedWatchlist());
const apiToken = ref<string>(sessionStorage.getItem(TOKEN_STORAGE_KEY) ?? "");
const authRequired = ref<boolean>(false);

const health = ref<HealthResponse | null>(null);
const healthOnline = ref<boolean>(false);
const newsCount = ref<number | null>(null);

const viewData = ref<MarketViewResponse | null>(null);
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
  market: "金融产品查询",
  news: "新闻汇总",
  watchlist: "我的关注",
};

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
  if (activeSection.value === "market") {
    void loadMarket();
  }
}

async function loadMarket(refreshNews = false) {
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
    const resp = await fetchMarketView(
      symbol.value,
      mode.value,
      apiToken.value,
      marketController.signal,
      refreshNews
    );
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
    await loadMarket(false);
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

function toggleMode() {
  mode.value = mode.value === "beginner" ? "pro" : "beginner";
  if (activeSection.value === "market") {
    void loadMarket();
  }
}

function openSymbol(sym: string) {
  const cleaned = sym.trim().toUpperCase();
  if (!cleaned) return;
  symbol.value = cleaned;
  customSymbol.value = cleaned;
  activeSection.value = "market";
  void loadMarket();
}

function addWatchSymbol(sym: string) {
  const cleaned = sym.trim().toUpperCase();
  if (!cleaned || watchlist.value.includes(cleaned)) return;
  watchlist.value = [...watchlist.value, cleaned];
  persistWatchlist(watchlist.value);
}

function removeWatchSymbol(sym: string) {
  watchlist.value = watchlist.value.filter((s) => s !== sym);
  persistWatchlist(watchlist.value);
}

function toggleWatchSymbol(sym: string) {
  if (watchlist.value.includes(sym)) {
    removeWatchSymbol(sym);
  } else {
    addWatchSymbol(sym);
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
            aria-label="打开导航菜单"
            @click="mobileNavOpen = !mobileNavOpen"
          >
            ☰
          </button>
          <h1 class="page-title">{{ SECTION_TITLES[activeSection] }}</h1>
        </div>

        <div class="controls">
          <form class="search-form" @submit.prevent="openSymbol(customSymbol)">
            <input
              v-model="customSymbol"
              placeholder="输入标的如 AAPL.US"
              aria-label="Canonical Symbol"
            />
            <button type="submit" class="btn-secondary" :disabled="!customSymbol.trim()">查询</button>
          </form>

          <button
            v-if="activeSection === 'market'"
            type="button"
            class="btn-toggle"
            :aria-pressed="mode === 'pro'"
            @click="toggleMode"
          >
            切换 {{ mode === "beginner" ? "Pro View" : "Beginner View" }}
          </button>
        </div>
      </header>

      <main class="main-content">
        <div v-if="authRequired" class="error-banner" role="alert">
          <strong>需要认证 (401)：</strong> 请在左下角「连接与 Token 设置」中输入 API Token 并点击保存。
        </div>

        <template v-if="activeSection === 'market'">
          <div class="quick-bar">
            <span class="muted">快捷标的：</span>
            <button
              v-for="preset in watchlist.length ? watchlist : DEFAULT_WATCHLIST"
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
            <strong>无法加载行情数据：</strong> {{ errorMsg }}
          </div>
          <div v-else-if="loading" class="loading-box" aria-live="polite" aria-busy="true">
            正在加载 {{ symbol }} ({{ mode }} 模式)...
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

        <WatchlistView
          v-else
          :watchlist="watchlist"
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
