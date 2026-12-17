<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import BeginnerDashboard from "./components/BeginnerDashboard.vue";
import ProDashboard from "./components/ProDashboard.vue";
import { ApiError, fetchAnalysis, fetchMarketView } from "./services/apiClient";
import type { AnalysisResponse, MarketViewResponse, UIMode } from "./types/api";

const PRESET_SYMBOLS = ["AAPL.US", "0700.HK", "600519.SHG"];
const TOKEN_STORAGE_KEY = "fh_session_api_token";

// REQ-FH-010: Default to UIMode.BEGINNER with one-click toggle to UIMode.PRO
const mode = ref<UIMode>("beginner");
const symbol = ref<string>("AAPL.US");
const customSymbol = ref<string>("AAPL.US");
const apiToken = ref<string>(sessionStorage.getItem(TOKEN_STORAGE_KEY) ?? "");
const authRequired = ref<boolean>(false);

const viewData = ref<MarketViewResponse | null>(null);
const analysisData = ref<AnalysisResponse | null>(null);
const analysisSymbol = ref<string | null>(null);
const analysisError = ref<string | null>(null);
const loading = ref<boolean>(false);
const analyzing = ref<boolean>(false);
const errorMsg = ref<string | null>(null);

let marketSeq = 0;
let analysisSeq = 0;
let marketController: AbortController | null = null;
let analysisController: AbortController | null = null;

const visibleAnalysis = computed(() => {
  if (!viewData.value || !analysisData.value) return null;
  return analysisSymbol.value === viewData.value.symbol ? analysisData.value : null;
});

function saveTokenAndReload() {
  const trimmed = apiToken.value.trim();
  if (trimmed) {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, trimmed);
  } else {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  }
  authRequired.value = false;
  void loadMarket();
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
    const resp = await fetchMarketView(symbol.value, mode.value, apiToken.value, marketController.signal);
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
  void loadMarket();
}

function selectSymbol(sym: string) {
  const cleaned = sym.trim().toUpperCase();
  if (!cleaned) return;
  symbol.value = cleaned;
  customSymbol.value = cleaned;
  void loadMarket();
}

onMounted(() => {
  void loadMarket();
});
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand">
        <h1>FinancialHub</h1>
        <span class="subtitle">Multi-Market Intelligence &amp; Quant Workbench</span>
      </div>

      <div class="controls">
        <div class="symbol-presets">
          <button
            v-for="preset in PRESET_SYMBOLS"
            :key="preset"
            class="chip"
            :class="{ active: symbol === preset }"
            :aria-pressed="symbol === preset"
            @click="selectSymbol(preset)"
          >
            {{ preset }}
          </button>
        </div>

        <form class="search-form" @submit.prevent="selectSymbol(customSymbol)">
          <input v-model="customSymbol" placeholder="e.g. AAPL.US" aria-label="Canonical Symbol" />
          <button type="submit" class="btn-secondary" :disabled="!customSymbol.trim()">Load</button>
        </form>

        <form class="search-form" @submit.prevent="saveTokenAndReload">
          <input
            v-model="apiToken"
            type="password"
            placeholder="Cloud API Token"
            aria-label="Cloud API Token"
            autocomplete="off"
          />
          <button type="submit" class="btn-secondary">Set Token</button>
        </form>

        <button class="btn-toggle" :aria-pressed="mode === 'pro'" @click="toggleMode">
          Switch to {{ mode === "beginner" ? "Pro View" : "Beginner View" }}
        </button>
      </div>
    </header>

    <main class="main-content">
      <div v-if="authRequired" class="error-banner" role="alert">
        <strong>Authentication Required (401):</strong> Enter your cloud API token above and click "Set Token".
      </div>
      <div v-else-if="errorMsg" class="error-banner" role="alert">
        <strong>Unable to load live data:</strong> {{ errorMsg }}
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
          @run-analysis="runAnalysis"
        />
        <ProDashboard v-else :view="viewData" :api-token="apiToken" />
      </template>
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
</template>
